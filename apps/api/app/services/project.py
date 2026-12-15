import asyncio
import html
import io
import json
import math
import re
import time
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime
from html.parser import HTMLParser

from app.core.http import get_http_client
from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.continuity import (
    ContinuityAuditRunModel,
    ContinuityFactModel,
    ContinuityIssueModel,
)
from app.models.project import STATUS_LABELS, ProjectModel, ProjectStatus
from app.models.pronunciation import PronunciationRuleModel
from app.models.segment_take import SegmentTakeEditRevisionModel, SegmentTakeModel
from app.models.tagging_job import TaggingJobModel
from app.models.user import UserModel
from app.schemas.project import (
    ProjectCounts,
    ProjectCreate,
    ProjectListResponse,
    ProjectResponse,
    ProjectUpdate,
    RawContentResponse,
)
from app.services.attachment import AttachmentService
from app.services.parser import ManuscriptParserService
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from novelova_core.models import PaginationMeta
from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

logger = setup_logger("novelova.project")

ACTIVE_DELETE_TASKS: dict[str, asyncio.Task] = {}
DELETE_CHAPTER_BATCH_SIZE = 25


class HTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.result: list[str] = []
        self.title_parts: list[str] = []
        self.in_title = False
        self.in_ignored = False
        self.ignored_tags = {
            "script",
            "style",
            "nav",
            "footer",
            "header",
            "svg",
            "noscript",
            "aside",
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag_lower = tag.lower()
        if tag_lower in self.ignored_tags:
            self.in_ignored = True
        elif tag_lower == "title":
            self.in_title = True
        elif tag_lower in (
            "p",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "li",
            "blockquote",
            "div",
            "br",
            "tr",
            "article",
        ):
            self.result.append("\n")

    def handle_endtag(self, tag: str):
        tag_lower = tag.lower()
        if tag_lower in self.ignored_tags:
            self.in_ignored = False
        elif tag_lower == "title":
            self.in_title = False
        elif tag_lower in (
            "p",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "li",
            "blockquote",
            "div",
            "article",
        ):
            self.result.append("\n")

    def handle_data(self, data: str):
        if self.in_title:
            self.title_parts.append(data)
        elif not self.in_ignored:
            self.result.append(data)


def utc_now() -> datetime:
    return datetime.now(UTC)


def infer_source_from_filename(filename: str | None) -> str | None:
    if not filename:
        return None
    lower = filename.lower()
    if lower.endswith(".docx"):
        return "DOCX"
    if lower.endswith(".pdf"):
        return "PDF"
    if lower.endswith(".epub"):
        return "EPUB"
    if lower.endswith(".rtf"):
        return "RTF"
    if lower.endswith(".txt"):
        return "TXT"
    if lower.endswith(".md"):
        return "MD"
    parts = filename.rsplit(".", 1)
    if len(parts) > 1:
        return parts[1].upper()
    return None


class ProjectService:
    @staticmethod
    def project_to_response(project: ProjectModel) -> ProjectResponse:
        thumbnail_url: str | None = None
        if project.thumbnail_attachment:
            thumbnail_url = AttachmentService.get_presigned_url(project.thumbnail_attachment)

        manuscript_url: str | None = None
        manuscript_filename: str | None = None
        manuscript_size: int | None = None

        if project.manuscript_attachment:
            manuscript_url = AttachmentService.get_presigned_url(project.manuscript_attachment)
            manuscript_filename = project.manuscript_attachment.filename
            manuscript_size = project.manuscript_attachment.size

        status_label = STATUS_LABELS.get(project.status, project.status.replace("_", " ").title())

        return ProjectResponse(
            id=project.id,
            title=project.title,
            author=project.author,
            owner=project.owner,
            source=project.source,
            status=project.status,
            status_label=status_label,
            rating=project.rating,
            language=project.language,
            genre=project.genre,
            publication_date=project.publication_date,
            created_date=project.created_date,
            isbn=project.isbn,
            thumbnail_attachment_id=project.thumbnail_attachment_id,
            thumbnail_url=thumbnail_url,
            manuscript_attachment_id=project.manuscript_attachment_id,
            manuscript_filename=manuscript_filename,
            manuscript_size=manuscript_size,
            manuscript_url=manuscript_url,
            settings=project.settings or {},
            created_at=project.created_at,
            updated_at=project.updated_at,
        )

    @staticmethod
    async def compute_project_status(project_id: str, db: AsyncSession) -> str:
        """Compute accurate pipeline status from chapters, segments, and tagging jobs."""
        ch_stmt = select(
            func.count(ChapterModel.id).label("total_chapters"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            or_(
                                ChapterModel.status == "complete",
                                ChapterModel.audio_url.is_not(None),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("synthesized_chapters"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            or_(
                                ChapterModel.status == "in_production",
                                ChapterModel.audio_job_status.in_(
                                    ("queued", "running", "processing")
                                ),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("active_chapters"),
        ).where(ChapterModel.project_id == project_id)
        ch_row = (await db.execute(ch_stmt)).one()

        total_chapters = int(ch_row.total_chapters or 0)
        synthesized_chapters = int(ch_row.synthesized_chapters or 0)
        active_chapters = int(ch_row.active_chapters or 0)

        if total_chapters == 0:
            return ProjectStatus.READY_TO_PARSE.value

        if synthesized_chapters >= total_chapters:
            return ProjectStatus.COMPLETE.value

        seg_stmt = (
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (
                                or_(
                                    ScriptSegmentModel.audio_status == "complete",
                                    ScriptSegmentModel.audio_url.is_not(None),
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("synthesized_segments"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (ScriptSegmentModel.is_dialogue.is_(True))
                                & (ScriptSegmentModel.speaker.is_not(None))
                                & (ScriptSegmentModel.speaker != "")
                                & (ScriptSegmentModel.speaker != "Narrator")
                                & (ScriptSegmentModel.speaker != "Unassigned"),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("tagged_dialogue"),
            )
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ChapterModel.project_id == project_id)
        )
        seg_row = (await db.execute(seg_stmt)).one()
        synthesized_segments = int(seg_row.synthesized_segments or 0)
        tagged_dialogue = int(seg_row.tagged_dialogue or 0)

        if synthesized_chapters > 0 or active_chapters > 0 or synthesized_segments > 0:
            return ProjectStatus.IN_PRODUCTION.value

        if tagged_dialogue > 0:
            return ProjectStatus.TAGGED.value

        # Also check if a tagging job explicitly completed for this project
        tag_job_stmt = select(func.count(TaggingJobModel.id)).where(
            TaggingJobModel.project_id == project_id,
            TaggingJobModel.status == "completed",
        )
        completed_tag_jobs = int((await db.execute(tag_job_stmt)).scalar() or 0)
        if completed_tag_jobs > 0:
            return ProjectStatus.TAGGED.value

        return ProjectStatus.PARSED.value

    @staticmethod
    async def recompute_project_status(
        project_id: str,
        db: AsyncSession,
        *,
        preserve_review: bool = True,
    ) -> str | None:
        """Recompute and persist a project's pipeline status."""
        project = await db.get(ProjectModel, project_id)
        if not project:
            return None
        if project.status == ProjectStatus.DELETING.value:
            return project.status
        if preserve_review and project.status == ProjectStatus.REVIEW.value:
            return project.status
        computed = await ProjectService.compute_project_status(project_id, db)
        if project.status != computed:
            project.status = computed
            await db.flush()
        return computed

    @staticmethod
    async def backfill_all_project_statuses(db: AsyncSession) -> int:
        """Recompute accurate pipeline statuses for all projects (preserving manual review)."""
        res = await db.execute(
            select(ProjectModel).where(ProjectModel.status != ProjectStatus.DELETING.value)
        )
        projects = list(res.scalars().all())
        updated_count = 0
        for project in projects:
            if project.status in (ProjectStatus.REVIEW.value, ProjectStatus.DELETING.value):
                continue
            computed = await ProjectService.compute_project_status(project.id, db)
            if project.status != computed:
                project.status = computed
                updated_count += 1
        if updated_count > 0:
            await db.flush()
        return updated_count

    @staticmethod
    async def list_projects(
        db: AsyncSession,
        current_user: UserModel,
        search: str | None = None,
        status: str | None = None,
        rating: int | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        sort_by: str = "updated_at",
        sort_order: str = "desc",
        page: int = 1,
        page_size: int = 50,
    ) -> ProjectListResponse:
        """List and filter projects, returning status counts and paginated items."""
        # Calculate counts across accessible projects efficiently via SQL aggregation
        is_admin = current_user.role == "admin"
        not_deleting = ProjectModel.status != ProjectStatus.DELETING.value
        counts_stmt = (
            select(ProjectModel.status, func.count(ProjectModel.id))
            .where(not_deleting)
            .group_by(ProjectModel.status)
        )
        if not is_admin:
            counts_stmt = counts_stmt.where(ProjectModel.user_id == current_user.id)
        counts_res = await db.execute(counts_stmt)
        status_map = dict(counts_res.all())
        total_all = sum(status_map.values())

        counts = ProjectCounts(
            all=total_all,
            ready_to_parse=status_map.get(ProjectStatus.READY_TO_PARSE.value, 0),
            parsed=status_map.get(ProjectStatus.PARSED.value, 0),
            tagged=status_map.get(ProjectStatus.TAGGED.value, 0),
            in_production=status_map.get(ProjectStatus.IN_PRODUCTION.value, 0),
            needs_review=status_map.get(ProjectStatus.REVIEW.value, 0),
            complete=status_map.get(ProjectStatus.COMPLETE.value, 0),
        )

        # Build filtered query
        query = (
            select(ProjectModel)
            .where(not_deleting)
            .options(
                selectinload(ProjectModel.thumbnail_attachment),
                selectinload(ProjectModel.manuscript_attachment),
            )
        )
        base_count_stmt = select(func.count(ProjectModel.id)).where(not_deleting)

        if not is_admin:
            query = query.where(ProjectModel.user_id == current_user.id)
            base_count_stmt = base_count_stmt.where(ProjectModel.user_id == current_user.id)

        if search and search.strip():
            term = f"%{search.strip().lower()}%"
            search_filter = or_(
                func.lower(ProjectModel.title).like(term),
                func.lower(ProjectModel.author).like(term),
            )
            query = query.where(search_filter)
            base_count_stmt = base_count_stmt.where(search_filter)

        if status and status != "all":
            if status in ("review", "needs_review"):
                target_status = ProjectStatus.REVIEW.value
            elif status == "in_production":
                target_status = ProjectStatus.IN_PRODUCTION.value
            elif status == "complete":
                target_status = ProjectStatus.COMPLETE.value
            elif status == "ready_to_parse":
                target_status = ProjectStatus.READY_TO_PARSE.value
            elif status == "parsed":
                target_status = ProjectStatus.PARSED.value
            elif status == "tagged":
                target_status = ProjectStatus.TAGGED.value
            else:
                target_status = status
            query = query.where(ProjectModel.status == target_status)
            base_count_stmt = base_count_stmt.where(ProjectModel.status == target_status)

        # Rating filtering: exact match (1-5, or 0 for unrated) OR range (min_rating..max_rating)
        if rating is not None:
            if rating == 0:
                rating_cond = ProjectModel.rating.is_(None)
            else:
                rating_cond = ProjectModel.rating == rating
            query = query.where(rating_cond)
            base_count_stmt = base_count_stmt.where(rating_cond)
        else:
            if min_rating is not None:
                query = query.where(ProjectModel.rating >= min_rating)
                base_count_stmt = base_count_stmt.where(ProjectModel.rating >= min_rating)
            if max_rating is not None:
                query = query.where(ProjectModel.rating <= max_rating)
                base_count_stmt = base_count_stmt.where(ProjectModel.rating <= max_rating)

        # Total filtered count
        has_filters = bool(
            (search and search.strip())
            or (status and status != "all")
            or rating is not None
            or min_rating is not None
            or max_rating is not None
        )
        if not has_filters:
            total_items = total_all
        else:
            total_items = (await db.execute(base_count_stmt)).scalar() or 0

        # Sorting (keep unrated projects last when sorting by rating)
        if sort_by == "rating":
            if sort_order.lower() == "asc":
                query = query.order_by(
                    ProjectModel.rating.is_(None).asc(),
                    ProjectModel.rating.asc(),
                    ProjectModel.updated_at.desc(),
                )
            else:
                query = query.order_by(
                    ProjectModel.rating.is_(None).asc(),
                    ProjectModel.rating.desc(),
                    ProjectModel.updated_at.desc(),
                )
        else:
            sort_column = getattr(ProjectModel, sort_by, ProjectModel.updated_at)
            if sort_order.lower() == "asc":
                query = query.order_by(sort_column.asc())
            else:
                query = query.order_by(sort_column.desc())

        # Pagination
        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size)

        result = await db.execute(query)
        items: Sequence[ProjectModel] = result.scalars().all()

        total_pages = max(1, math.ceil(total_items / page_size)) if total_items > 0 else 1

        meta = PaginationMeta(
            page=page,
            page_size=page_size,
            total_items=total_items,
            total_pages=total_pages,
        )

        return ProjectListResponse(
            items=[ProjectService.project_to_response(p) for p in items],
            counts=counts,
            meta=meta,
        )

    @staticmethod
    async def get_project_by_id(
        project_id: str,
        db: AsyncSession,
        *,
        include_deleting: bool = False,
    ) -> ProjectModel:
        query = (
            select(ProjectModel)
            .options(
                selectinload(ProjectModel.thumbnail_attachment),
                selectinload(ProjectModel.manuscript_attachment),
            )
            .where(ProjectModel.id == project_id)
        )
        if not include_deleting:
            query = query.where(ProjectModel.status != ProjectStatus.DELETING.value)
        result = await db.execute(query)
        project = result.scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")
        return project

    @staticmethod
    async def create_project(
        payload: ProjectCreate,
        current_user: UserModel,
        db: AsyncSession,
    ) -> ProjectModel:
        # Claim attachments if supplied
        if payload.thumbnail_attachment_id:
            await AttachmentService.claim_attachment(payload.thumbnail_attachment_id, db)

        source = payload.source
        if payload.manuscript_attachment_id:
            manuscript = await AttachmentService.claim_attachment(
                payload.manuscript_attachment_id, db
            )
            if not source:
                source = infer_source_from_filename(manuscript.filename)

        author = payload.author or current_user.name
        owner = payload.owner or current_user.handle

        project = ProjectModel(
            title=payload.title,
            author=author,
            owner=owner,
            source=source,
            status=payload.status or ProjectStatus.READY_TO_PARSE.value,
            rating=payload.rating,
            language=payload.language,
            genre=payload.genre,
            publication_date=payload.publication_date,
            created_date=payload.created_date or utc_now().strftime("%Y-%m-%d"),
            isbn=payload.isbn,
            thumbnail_attachment_id=payload.thumbnail_attachment_id,
            manuscript_attachment_id=payload.manuscript_attachment_id,
            user_id=current_user.id,
        )

        db.add(project)
        await db.flush()
        logger.info("Created project: %s (id: %s)", project.title, project.id)
        return await ProjectService.get_project_by_id(project.id, db)

    @staticmethod
    async def update_project(
        project_id: str,
        payload: ProjectUpdate,
        db: AsyncSession,
    ) -> ProjectModel:
        project = await ProjectService.get_project_by_id(project_id, db)

        if payload.title is not None:
            project.title = payload.title
        if payload.author is not None:
            project.author = payload.author
        if payload.owner is not None:
            project.owner = payload.owner
        if payload.source is not None:
            project.source = payload.source
        if payload.status is not None:
            project.status = payload.status
        if "rating" in payload.model_fields_set:
            project.rating = (
                None if (payload.rating is None or payload.rating == 0) else payload.rating
            )
        if payload.language is not None:
            project.language = payload.language
        if payload.genre is not None:
            project.genre = payload.genre
        if payload.publication_date is not None:
            project.publication_date = payload.publication_date
        if payload.created_date is not None:
            project.created_date = payload.created_date
        if payload.isbn is not None:
            project.isbn = payload.isbn

        if payload.thumbnail_attachment_id is not None:
            if payload.thumbnail_attachment_id == "":
                project.thumbnail_attachment_id = None
                project.thumbnail_attachment = None
            else:
                await AttachmentService.claim_attachment(payload.thumbnail_attachment_id, db)
                project.thumbnail_attachment_id = payload.thumbnail_attachment_id

        if payload.manuscript_attachment_id is not None:
            if payload.manuscript_attachment_id == "":
                project.manuscript_attachment_id = None
                project.manuscript_attachment = None
            else:
                manuscript = await AttachmentService.claim_attachment(
                    payload.manuscript_attachment_id, db
                )
                project.manuscript_attachment_id = payload.manuscript_attachment_id
                if not project.source:
                    project.source = infer_source_from_filename(manuscript.filename)

        project.updated_at = utc_now()
        await db.flush()
        logger.info("Updated project: %s (id: %s)", project.title, project.id)
        return await ProjectService.get_project_by_id(project.id, db)

    @classmethod
    def schedule_delete_task(cls, project_id: str) -> asyncio.Task:
        """Schedule (or reuse an active) background purge task for a project."""
        existing_task = ACTIVE_DELETE_TASKS.get(project_id)
        if existing_task and not existing_task.done():
            return existing_task

        task = asyncio.create_task(cls._execute_delete_project_worker(project_id))
        ACTIVE_DELETE_TASKS[project_id] = task
        return task

    @classmethod
    async def enqueue_delete_project(
        cls,
        project_id: str,
        db: AsyncSession,
        *,
        user_id: str | None = None,
    ) -> dict[str, object]:
        """Mark project as deleting immediately and purge all rows asynchronously in batches."""
        project = await db.get(ProjectModel, project_id)
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")

        title = project.title
        owner_user_id = user_id or project.user_id
        if project.status != ProjectStatus.DELETING.value:
            project.status = ProjectStatus.DELETING.value
            project.updated_at = utc_now()
            await db.commit()

        # Cancel any in-process parse/format jobs targeting this project so they stop inserting rows
        try:
            from app.services.parse_job import ACTIVE_PARSE_TASKS

            for key in (project_id, f"{project_id}_format"):
                running_task = ACTIVE_PARSE_TASKS.get(key)
                if running_task and not running_task.done():
                    running_task.cancel()
        except Exception:
            pass

        job_id: str | None = None
        if owner_user_id:
            from app.services.background_jobs import BackgroundJobService

            job = await BackgroundJobService.enqueue(
                user_id=owner_user_id,
                project_id=None,
                job_type="project_delete",
                title=f"Deleting '{title}'",
                db=db,
                payload={"project_id": project_id, "title": title},
                max_retries=2,
                initial_step="Queued for batched deletion...",
            )
            job_id = job.id
        else:
            cls.schedule_delete_task(project_id)

        logger.info(
            "Queued background deletion for project: %s (id: %s, job_id: %s)",
            title,
            project_id,
            job_id,
        )
        return {
            "deleted": True,
            "queued": True,
            "status": ProjectStatus.DELETING.value,
            "id": project_id,
            "job_id": job_id,
        }

    @classmethod
    async def _execute_delete_project_worker(
        cls,
        project_id: str,
        *,
        progress_callback=None,
    ) -> int:
        """Background worker that purges a project and all child rows in small SQL batches."""
        started = time.monotonic()
        factory = get_session_factory()
        purged_chapters = 0

        try:
            # 1. Remove continuity rows first so chapter/segment deletes don't trigger SET NULL scans
            async with factory() as db:
                await db.execute(
                    delete(ContinuityIssueModel).where(
                        ContinuityIssueModel.project_id == project_id
                    )
                )
                await db.execute(
                    delete(ContinuityFactModel).where(ContinuityFactModel.project_id == project_id)
                )
                await db.execute(
                    delete(ContinuityAuditRunModel).where(
                        ContinuityAuditRunModel.project_id == project_id
                    )
                )
                await db.commit()

            # 2. Fetch chapter IDs only (tiny memory footprint) and purge child tables in batches
            async with factory() as db:
                chapter_ids = list(
                    (
                        await db.execute(
                            select(ChapterModel.id).where(ChapterModel.project_id == project_id)
                        )
                    )
                    .scalars()
                    .all()
                )

            total_chapters = len(chapter_ids)
            for i in range(0, total_chapters, DELETE_CHAPTER_BATCH_SIZE):
                batch = chapter_ids[i : i + DELETE_CHAPTER_BATCH_SIZE]
                async with factory() as db:
                    await db.execute(
                        delete(SegmentTakeEditRevisionModel).where(
                            SegmentTakeEditRevisionModel.chapter_id.in_(batch)
                        )
                    )
                    await db.execute(
                        delete(SegmentTakeModel).where(SegmentTakeModel.chapter_id.in_(batch))
                    )
                    await db.execute(
                        delete(ScriptSegmentModel).where(ScriptSegmentModel.chapter_id.in_(batch))
                    )
                    await db.execute(delete(ChapterModel).where(ChapterModel.id.in_(batch)))
                    await db.commit()
                purged_chapters += len(batch)
                if progress_callback:
                    await progress_callback(
                        purged_chapters,
                        total_chapters,
                        f"Purged {purged_chapters} / {total_chapters} chapters...",
                    )
                # Yield to event loop so concurrent API traffic remains responsive
                await asyncio.sleep(0)

            # 3. Delete any remaining project-scoped takes and finally the project row via SQL DELETE
            # (DB-level ON DELETE CASCADE cleans up remaining small tables without ORM loading)
            async with factory() as db:
                await db.execute(
                    delete(SegmentTakeEditRevisionModel).where(
                        SegmentTakeEditRevisionModel.project_id == project_id
                    )
                )
                await db.execute(
                    delete(SegmentTakeModel).where(SegmentTakeModel.project_id == project_id)
                )
                await db.execute(delete(ProjectModel).where(ProjectModel.id == project_id))
                await db.commit()

            # 4. Best-effort cleanup of local raw-text cache file
            try:
                raw_cache_path = AttachmentService.get_local_file_path(f"{project_id}_raw_text.txt")
                if raw_cache_path.exists():
                    raw_cache_path.unlink(missing_ok=True)
            except Exception as cache_exc:
                logger.warning(
                    "Could not remove raw text cache for deleted project %s: %s",
                    project_id,
                    cache_exc,
                )

            elapsed = time.monotonic() - started
            logger.info(
                "Background deletion completed for project %s (%d chapters purged in %.2fs)",
                project_id,
                purged_chapters,
                elapsed,
            )
            return purged_chapters
        except Exception as exc:
            logger.error(
                "Background deletion failed for project %s after %d chapters: %s",
                project_id,
                purged_chapters,
                exc,
                exc_info=True,
            )
            raise
        finally:
            ACTIVE_DELETE_TASKS.pop(project_id, None)

    @staticmethod
    async def delete_project(
        project_id: str,
        db: AsyncSession,
    ) -> dict[str, object]:
        return await ProjectService.enqueue_delete_project(project_id, db)

    @staticmethod
    async def get_raw_manuscript_chunk(
        project_id: str,
        offset: int = 0,
        limit: int = 150_000,
        db: AsyncSession | None = None,
    ) -> RawContentResponse:
        """
        Fetch a paginated slice of the raw unparsed manuscript text with cursor pagination.
        Slices cleanly at paragraph/newline boundaries to optimize rendering speed and network bandwidth.
        """
        if db is None:
            raise ValidationError("Database session required")

        stmt = (
            select(ProjectModel)
            .where(ProjectModel.id == project_id)
            .options(selectinload(ProjectModel.manuscript_attachment))
        )
        res = await db.execute(stmt)
        project = res.scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project with ID '{project_id}' not found")

        if not project.manuscript_attachment:
            raise ValidationError("No manuscript file has been uploaded for this project.")

        # Resolve local cache path for extracted raw text
        raw_cache_path = AttachmentService.get_local_file_path(f"{project.id}_raw_text.txt")

        # If raw cache does not exist yet, extract once and write to disk cache
        if not raw_cache_path.exists():
            content_bytes = await AttachmentService.get_attachment_bytes(
                project.manuscript_attachment
            )
            if not content_bytes or len(content_bytes) == 0:
                raise ValidationError("The attached manuscript file is empty.")

            filename = project.manuscript_attachment.filename or "manuscript.txt"
            raw_text = ManuscriptParserService.read_manuscript_bytes(content_bytes, filename)
            if not raw_text.strip():
                raise ValidationError(f"Could not extract any readable text from '{filename}'.")

            try:
                raw_cache_path.parent.mkdir(parents=True, exist_ok=True)
                raw_cache_path.write_bytes(raw_text.encode("utf-8"))
            except Exception as exc:
                logger.warning(
                    "Could not persist raw text cache for project %s: %s", project.id, exc
                )

        file_size = raw_cache_path.stat().st_size
        safe_offset = max(0, min(offset, file_size))
        effective_limit = max(10, min(limit, 500_000))

        if safe_offset >= file_size:
            return RawContentResponse(
                project_id=project.id,
                offset=safe_offset,
                limit=effective_limit,
                chunk_size=0,
                total_characters=file_size,
                has_more=False,
                next_offset=None,
                content="",
            )

        with open(raw_cache_path, "rb") as f:
            f.seek(safe_offset)
            read_bytes_limit = min(effective_limit + 4096, file_size - safe_offset)
            raw_bytes = f.read(read_bytes_limit)

        # Trim any incomplete trailing UTF-8 multibyte sequence at the end of the byte slice
        if safe_offset + len(raw_bytes) < file_size:
            while raw_bytes and (raw_bytes[-1] & 0xC0) == 0x80:
                raw_bytes = raw_bytes[:-1]
            if raw_bytes and raw_bytes[-1] >= 0xC0:
                raw_bytes = raw_bytes[:-1]

        raw_chunk = raw_bytes.decode("utf-8", errors="replace")

        end_idx = min(len(raw_chunk), effective_limit)
        if safe_offset + len(raw_chunk[:end_idx].encode("utf-8")) < file_size:
            search_start = max(0, end_idx - 2000)
            search_zone = raw_chunk[search_start:end_idx]
            last_double_nl = search_zone.rfind("\n\n")
            if last_double_nl != -1:
                end_idx = search_start + last_double_nl + 2
            else:
                last_nl = search_zone.rfind("\n")
                if last_nl != -1:
                    end_idx = search_start + last_nl + 1

        final_content = raw_chunk[:end_idx]
        consumed_bytes = len(final_content.encode("utf-8"))
        next_byte_offset = safe_offset + consumed_bytes
        has_more = next_byte_offset < file_size
        next_offset = next_byte_offset if has_more else None

        return RawContentResponse(
            project_id=project.id,
            offset=safe_offset,
            limit=effective_limit,
            chunk_size=len(final_content),
            total_characters=file_size,
            has_more=has_more,
            next_offset=next_offset,
            content=final_content,
        )

    @staticmethod
    async def export_project_archive(
        project_id: str,
        db: AsyncSession,
    ) -> tuple[io.BytesIO, str]:
        """
        Builds a complete, self-contained ZIP archive containing:
        - README.md (LLM system manifesto & project overview)
        - project-metadata.json
        - characters/characters.json & characters/dramatis-personae.md
        - pronunciation/rules.json & pronunciation/glossary.md
        - chapters/chapter-XX.md & chapters/chapter-XX.jsonl
        - full-script/complete-script.md & full-script/complete-script.jsonl
        - source/[original-filename]
        """
        project = await ProjectService.get_project_by_id(project_id, db)

        # 1. Fetch chapters with segments
        ch_stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.order_index, ChapterModel.chapter_number)
            .options(selectinload(ChapterModel.segments))
        )
        chapters = list((await db.execute(ch_stmt)).scalars().all())

        # 2. Fetch characters
        char_stmt = (
            select(CharacterModel)
            .where(CharacterModel.project_id == project_id)
            .order_by(CharacterModel.dialogue_count.desc())
        )
        characters = list((await db.execute(char_stmt)).scalars().all())

        # 3. Fetch pronunciation rules
        rules_stmt = (
            select(PronunciationRuleModel)
            .where(PronunciationRuleModel.project_id == project_id)
            .order_by(PronunciationRuleModel.phrase)
        )
        pronunciation_rules = list((await db.execute(rules_stmt)).scalars().all())

        # 4. Total statistics
        total_words = sum(ch.word_count for ch in chapters)
        all_segments: list[tuple[int, ScriptSegmentModel]] = []
        for ch in chapters:
            for seg in ch.segments:
                all_segments.append((ch.chapter_number, seg))

        total_segments = len(all_segments)
        dialogue_segments = [s for _, s in all_segments if s.is_dialogue]
        total_dialogues = len(dialogue_segments)
        tagged_dialogues = sum(
            1 for s in dialogue_segments if s.speaker and s.speaker != "Narrator"
        )
        tag_ratio = (tagged_dialogues / total_dialogues * 100) if total_dialogues > 0 else 0.0

        # Slug for filenames
        slug = re.sub(r"[^a-z0-9]+", "-", (project.title or "project").lower()).strip("-")
        archive_name = f"novelova-{(slug or 'project')}-raw-export.zip"

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            # A. project-metadata.json
            metadata_dict = {
                "project_id": project.id,
                "title": project.title,
                "author": project.author or "Unknown",
                "source": project.source,
                "status": project.status,
                "language": project.language or "en",
                "genre": project.genre,
                "total_chapters": len(chapters),
                "total_words": total_words,
                "total_segments": total_segments,
                "total_dialogue_lines": total_dialogues,
                "tagged_dialogue_lines": tagged_dialogues,
                "tagged_percentage": round(tag_ratio, 1),
                "settings": project.settings or {},
                "exported_at": utc_now().isoformat(),
            }
            zf.writestr("project-metadata.json", json.dumps(metadata_dict, indent=2))

            # B. characters/characters.json & dramatis-personae.md
            chars_list = [
                {
                    "id": c.id,
                    "name": c.name,
                    "slug": c.slug,
                    "gender": c.gender,
                    "role_description": c.role_description,
                    "dialogue_count": c.dialogue_count,
                    "word_count": c.word_count,
                    "chapters_span": c.chapters_span,
                    "assigned_voice_name": c.assigned_voice_name,
                    "is_system": c.is_system,
                    "aliases": c.aliases or [],
                }
                for c in characters
            ]
            zf.writestr("characters/characters.json", json.dumps(chars_list, indent=2))

            dp_md_lines = [
                f"# Dramatis Personae: {project.title}",
                f"**Total Characters Discovered:** {len(characters)}",
                "",
                "| Character | Gender | Aliases | Lines | Words | Voice Casting |",
                "| :--- | :--- | :--- | :---: | :---: | :--- |",
            ]
            for c in characters:
                alias_str = ", ".join(c.aliases) if c.aliases else "—"
                voice_str = c.assigned_voice_name or "Unassigned"
                dp_md_lines.append(
                    f"| **{c.name}** | {c.gender} | {alias_str} | {c.dialogue_count} | {c.word_count} | {voice_str} |"
                )
            zf.writestr("characters/dramatis-personae.md", "\n".join(dp_md_lines) + "\n")

            # C. pronunciation/rules.json & glossary.md
            rules_list = [
                {
                    "id": r.id,
                    "phrase": r.phrase,
                    "replacement": r.replacement,
                    "match_case": r.match_case,
                    "scope": r.scope,
                    "occurrences_count": r.occurrences_count,
                    "is_active": r.is_active,
                }
                for r in pronunciation_rules
            ]
            zf.writestr("pronunciation/rules.json", json.dumps(rules_list, indent=2))

            glossary_lines = [
                f"# Pronunciation & Universe Glossary: {project.title}",
                f"**Active Rules:** {len([r for r in pronunciation_rules if r.is_active])} of {len(pronunciation_rules)}",
                "",
                "| Original Phrase / Term | Spoken Replacement / Phonetics | Match Case | Scope |",
                "| :--- | :--- | :---: | :--- |",
            ]
            for r in pronunciation_rules:
                mc = "Yes" if r.match_case else "No"
                glossary_lines.append(f"| **{r.phrase}** | `{r.replacement}` | {mc} | {r.scope} |")
            zf.writestr("pronunciation/glossary.md", "\n".join(glossary_lines) + "\n")

            # D. chapters/ and full-script/
            full_script_md_parts: list[str] = [
                f"# Complete Script: {project.title}",
                f"**Author:** {project.author or 'Unknown'}",
                "",
            ]
            full_script_jsonl_lines: list[str] = []

            for ch in chapters:
                ch_num = ch.chapter_number
                ch_md_lines = [f"# Chapter {ch_num}: {ch.title}", ""]
                ch_jsonl_lines = []

                full_script_md_parts.append(f"## Chapter {ch_num}: {ch.title}")
                full_script_md_parts.append("")

                for seg in ch.segments:
                    spk = seg.speaker or ("Narrator" if not seg.is_dialogue else "Unassigned")
                    emotion_tag = f" {seg.emotion}" if seg.emotion else ""

                    if seg.is_dialogue:
                        md_line = f"[{spk}]{emotion_tag}\n{seg.text}"
                    elif seg.delivery_type == "internal_thought" or seg.is_internal_thought:
                        md_line = f"[internal_thought]\n{seg.text}"
                    elif seg.delivery_type == "system_prompt":
                        md_line = f"[system_prompt]\n{seg.text}"
                    else:
                        md_line = f"[Narrator]\n{seg.text}"

                    ch_md_lines.append(md_line)
                    ch_md_lines.append("")

                    full_script_md_parts.append(md_line)
                    full_script_md_parts.append("")

                    seg_record = {
                        "chapter_id": ch.id,
                        "chapter_number": ch_num,
                        "order_index": seg.order_index,
                        "text": seg.text,
                        "delivery_type": seg.delivery_type,
                        "continuation_type": seg.continuation_type,
                        "is_dialogue": seg.is_dialogue,
                        "is_internal_thought": seg.is_internal_thought,
                        "speaker": seg.speaker,
                        "speaker_gender": seg.speaker_gender,
                        "emotion": seg.emotion,
                        "character_id": seg.character_id,
                    }
                    rec_str = json.dumps(seg_record, ensure_ascii=False)
                    ch_jsonl_lines.append(rec_str)
                    full_script_jsonl_lines.append(rec_str)

                zf.writestr(f"chapters/chapter-{ch_num:02d}.md", "\n".join(ch_md_lines))
                zf.writestr(
                    f"chapters/chapter-{ch_num:02d}.jsonl", "\n".join(ch_jsonl_lines) + "\n"
                )

            zf.writestr("full-script/complete-script.md", "\n".join(full_script_md_parts))
            zf.writestr(
                "full-script/complete-script.jsonl", "\n".join(full_script_jsonl_lines) + "\n"
            )

            # E. README.md
            readme_text = f"""# Novelova Project Context: {project.title}
**Author:** {project.author or "Unknown"}
**Language:** {project.language or "en"}
**Total Chapters:** {len(chapters)}
**Total Words:** {total_words}
**Total Dialogue Lines:** {total_dialogues}
**Tagged Dialogue Ratio:** {tagged_dialogues} / {total_dialogues} ({tag_ratio:.1f}%)
**Export Timestamp:** {utc_now().isoformat()}

---

## 1. Project Overview & LLM System Prompt
This archive contains the complete parsed, formatted, and attributed script for the novel **"{project.title}"**.
When ingesting this project for continuing the story, writing dialogue, performing character consistency checks, generating audio scripts, or translation:
- Refer to `characters/dramatis-personae.md` for canonical character names, aliases, assigned genders, and vocal archetypes.
- Refer to `pronunciation/glossary.md` for universe-specific terms, acronym expansions, and phonetic replacements.
- Refer to `chapters/` for chapter-by-chapter scripts in both Markdown (`.md`) and structured JSON Lines (`.jsonl`).
- Refer to `full-script/complete-script.md` for a single-file continuous reading stream.

---

## 2. Formatting & Delivery Conventions
In the Markdown script files (`.md`):
- `[Speaker Name]`: Spoken dialogue delivered by an attributed character.
- `[Speaker Name] [emotion]`: Spoken dialogue with paralinguistic or emotional delivery cues (e.g., `[whisper]`, `[sigh]`, `[laugh]`, `[groan]`).
- `[Narrator]`: Third-person or descriptive narrative prose beats.
- `[internal_thought]`: Silent internal monologue (recalled memories or introspection).
- `[system_prompt]`: In-universe blue-screen system interface messages, skill activations, or quest notifications.

---

## 3. Dramatis Personae Summary
| Character | Gender | Aliases | Lines | Words | Voice Casting |
| :--- | :--- | :--- | :---: | :---: | :--- |
"""
            for c in characters[:25]:
                alias_str = ", ".join(c.aliases) if c.aliases else "—"
                voice_str = c.assigned_voice_name or "Unassigned"
                readme_text += f"| **{c.name}** | {c.gender} | {alias_str} | {c.dialogue_count} | {c.word_count} | {voice_str} |\n"

            if len(characters) > 25:
                readme_text += f"\n*(Showing top 25 of {len(characters)} characters. See `characters/dramatis-personae.md` for complete list)*\n"

            readme_text += """
---

## 4. Archive Layout
- `README.md`: This context manifesto.
- `project-metadata.json`: Machine-readable project configuration.
- `characters/`: Character bible (`characters.json`) and reference table (`dramatis-personae.md`).
- `pronunciation/`: Phonetic substitutions (`rules.json`) and glossary table (`glossary.md`).
- `chapters/`: Individual chapter scripts in Markdown and JSONL.
- `full-script/`: Concatenated whole-novel script (`complete-script.md`, `complete-script.jsonl`).
- `source/`: Original source manuscript file as uploaded (if attached).
"""
            zf.writestr("README.md", readme_text)

            # F. source/
            if project.manuscript_attachment:
                try:
                    src_bytes = await AttachmentService.get_attachment_bytes(
                        project.manuscript_attachment
                    )
                    zf.writestr(f"source/{project.manuscript_attachment.filename}", src_bytes)
                except Exception as exc:
                    logger.warning("Could not include original manuscript in export: %s", exc)

        buf.seek(0)
        return buf, archive_name

    @staticmethod
    async def import_text_from_url(url: str) -> tuple[str, str | None]:
        """Fetch a webpage and extract cleaned readability text (with SSRF protection)."""
        import ipaddress
        import socket
        from urllib.parse import urlparse

        url = url.strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValidationError("URL must be a valid http:// or https:// address")

        hostname = parsed.hostname.strip().lower()
        if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or hostname.endswith(".local"):
            raise ValidationError(
                "Fetching from local or internal network addresses is not permitted"
            )

        try:
            addr_infos = socket.getaddrinfo(
                hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
            )
        except socket.gaierror as exc:
            raise ValidationError(f"Could not resolve hostname '{hostname}': {exc}")

        for info in addr_infos:
            ip_str = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if not ip_obj.is_global:
                raise ValidationError(
                    "Fetching from private, loopback, or link-local IP addresses is not permitted"
                )

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
        }

        try:
            client = get_http_client()
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "")
            if "application/json" in content_type or "text/plain" in content_type:
                return resp.text, None
            html_text = resp.text
        except Exception as exc:
            logger.warning("Failed to fetch URL %s: %s", url, exc)
            raise ValidationError(f"Failed to fetch content from URL: {exc}")

        parser = HTMLTextExtractor()
        try:
            parser.feed(html_text)
        except Exception:
            pass

        raw_text = "".join(parser.result)
        raw_title = "".join(parser.title_parts).strip() or None

        lines = [html.unescape(line).strip() for line in raw_text.split("\n")]
        paragraphs = [line for line in lines if line]
        cleaned_text = "\n\n".join(paragraphs)

        if not cleaned_text:
            raise ValidationError("No readable text could be extracted from this URL.")

        return cleaned_text, raw_title
