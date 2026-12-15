import asyncio
import json
import re
import shutil
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import botocore.config
from app.core.config import settings
from app.models.attachment import AttachmentModel
from boto3.s3.transfer import TransferConfig
from fastapi import UploadFile
from novelova_core.exceptions import ForbiddenError, NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.attachment")

MAX_ATTACHMENT_SIZE_BYTES = 250 * 1024 * 1024  # 250 MB
DEFAULT_CHUNK_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_CHUNK_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB per chunk safety cap
MAX_CHUNK_COUNT = 500
CHUNKED_UPLOAD_TTL_SECONDS = 24 * 60 * 60  # 24 hours

_R2_TRANSFER_CONFIG = TransferConfig(
    multipart_threshold=5 * 1024 * 1024,
    multipart_chunksize=5 * 1024 * 1024,
    max_concurrency=4,
    use_threads=True,
)

_s3_client: Any = None


def get_s3_client():
    """Retrieve or initialize the S3/R2 boto3 client."""
    global _s3_client
    if _s3_client is None and settings.is_r2_configured:
        logger.info(
            "Initializing S3/R2 client for bucket: %s on endpoint: %s",
            settings.R2_BUCKET,
            settings.r2_effective_endpoint,
        )
        _s3_client = boto3.client(
            "s3",
            endpoint_url=settings.r2_effective_endpoint,
            aws_access_key_id=settings.R2_ACCESS_KEY_ID,
            aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
            region_name=settings.R2_REGION or "auto",
            config=botocore.config.Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=60,
                read_timeout=900,
                retries={"max_attempts": 5},
            ),
        )
    return _s3_client


def sanitize_filename(filename: str) -> str:
    """Sanitize filename to prevent path traversal or invalid characters."""
    clean = re.sub(r"[^a-zA-Z0-9_.-]", "_", filename)
    return clean or "unnamed_file"


class AttachmentService:
    @staticmethod
    async def _upload_local_file_to_r2(
        local_path: Path,
        object_key: str,
        content_type: str,
        size: int,
    ) -> None:
        """Stream a local file to R2 using boto3 multipart transfer for large files."""
        s3 = get_s3_client()
        if not s3:
            logger.info(
                "R2 credentials not fully configured; storing attachment locally at uploads/%s",
                object_key,
            )
            return

        try:
            await asyncio.to_thread(
                s3.upload_file,
                str(local_path),
                settings.R2_BUCKET,
                object_key,
                ExtraArgs={"ContentType": content_type},
                Config=_R2_TRANSFER_CONFIG,
            )
            logger.info(
                "Uploaded object to R2: %s (%d bytes)",
                object_key,
                size,
            )
        except Exception as exc:
            logger.error("R2 upload failed for key %s: %s", object_key, exc)
            raise ValidationError(f"Failed to upload file to storage: {exc}")

    @staticmethod
    async def upload_bytes(
        content: bytes,
        filename: str,
        content_type: str,
        db: AsyncSession,
    ) -> tuple[AttachmentModel, str]:
        """Upload raw bytes to R2/local storage and create an unclaimed Attachment record."""
        if len(content) == 0:
            raise ValidationError("File content cannot be empty")
        if len(content) > MAX_ATTACHMENT_SIZE_BYTES:
            raise ValidationError(
                f"File size exceeds {MAX_ATTACHMENT_SIZE_BYTES // (1024 * 1024)} MB limit."
            )

        attachment_id = str(uuid.uuid4())
        safe_filename = sanitize_filename(filename)
        object_key = f"attachments/{attachment_id}/{safe_filename}"

        # Cache locally first (non-blocking) so large files can stream to R2 without extra RAM copies
        local_path = AttachmentService.get_local_file_path(object_key)

        def _write_local() -> None:
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(content)

        local_cached = False
        try:
            await asyncio.to_thread(_write_local)
            local_cached = True
        except Exception as local_err:
            logger.warning("Could not cache attachment locally at %s: %s", object_key, local_err)

        # Upload to R2 if configured (offloaded off event loop)
        s3 = get_s3_client()
        if s3:
            if local_cached:
                await AttachmentService._upload_local_file_to_r2(
                    local_path=local_path,
                    object_key=object_key,
                    content_type=content_type,
                    size=len(content),
                )
            else:
                try:
                    await asyncio.to_thread(
                        s3.put_object,
                        Bucket=settings.R2_BUCKET,
                        Key=object_key,
                        Body=content,
                        ContentType=content_type,
                    )
                    logger.info(
                        "Uploaded object to R2: %s (%d bytes)",
                        object_key,
                        len(content),
                    )
                except Exception as exc:
                    logger.error("R2 upload failed for key %s: %s", object_key, exc)
                    raise ValidationError(f"Failed to upload file to storage: {exc}")
        elif not local_cached:
            raise ValidationError("Failed to persist attachment to storage")
        else:
            logger.info(
                "R2 credentials not fully configured; storing attachment locally at uploads/%s",
                object_key,
            )

        attachment = AttachmentModel(
            id=attachment_id,
            key=object_key,
            filename=filename,
            content_type=content_type,
            size=len(content),
            claimed_at=None,
        )
        db.add(attachment)
        await db.flush()

        presigned_url = AttachmentService.get_presigned_url(attachment)
        return attachment, presigned_url

    @staticmethod
    async def upload_file(
        file: UploadFile,
        db: AsyncSession,
    ) -> tuple[AttachmentModel, str]:
        """Upload a file to R2 storage and create an unclaimed Attachment record."""
        if not file.filename:
            raise ValidationError("File must have a valid filename")

        content = await file.read()
        return await AttachmentService.upload_bytes(
            content=content,
            filename=file.filename,
            content_type=file.content_type or "application/octet-stream",
            db=db,
        )

    @staticmethod
    def _get_chunked_root_dir() -> Path:
        return AttachmentService.get_local_storage_dir().resolve() / "_chunked"

    @staticmethod
    def _get_chunked_upload_dir(upload_id: str) -> Path:
        try:
            normalized = str(uuid.UUID(upload_id))
        except ValueError:
            raise ValidationError("Invalid upload session ID")
        root = AttachmentService._get_chunked_root_dir()
        target = (root / normalized).resolve()
        if not target.is_relative_to(root):
            raise ForbiddenError("Invalid upload session path")
        return target

    @staticmethod
    def _read_manifest_sync(upload_dir: Path) -> dict[str, Any]:
        manifest_path = upload_dir / "manifest.json"
        if not manifest_path.is_file():
            raise NotFoundError("Upload session not found or expired")
        return json.loads(manifest_path.read_text(encoding="utf-8"))

    @staticmethod
    async def init_chunked_upload(
        *,
        filename: str,
        content_type: str,
        total_size: int,
        total_chunks: int,
        user_id: str,
    ) -> dict[str, Any]:
        """Initialize a chunked upload session for large files."""
        clean_name = filename.strip()
        if not clean_name:
            raise ValidationError("File must have a valid filename")
        if total_size <= 0:
            raise ValidationError("File content cannot be empty")
        if total_size > MAX_ATTACHMENT_SIZE_BYTES:
            raise ValidationError(
                f"File size exceeds {MAX_ATTACHMENT_SIZE_BYTES // (1024 * 1024)} MB limit."
            )
        if total_chunks < 1 or total_chunks > MAX_CHUNK_COUNT:
            raise ValidationError(f"Invalid chunk count: must be between 1 and {MAX_CHUNK_COUNT}")

        upload_id = str(uuid.uuid4())
        upload_dir = AttachmentService._get_chunked_upload_dir(upload_id)
        manifest = {
            "upload_id": upload_id,
            "user_id": user_id,
            "filename": clean_name,
            "content_type": content_type or "application/octet-stream",
            "total_size": total_size,
            "total_chunks": total_chunks,
            "created_at": time.time(),
        }

        def _create_session() -> None:
            upload_dir.mkdir(parents=True, exist_ok=True)
            (upload_dir / "manifest.json").write_text(
                json.dumps(manifest),
                encoding="utf-8",
            )

        await asyncio.to_thread(_create_session)
        logger.info(
            "Initialized chunked upload %s for %s (%d bytes, %d chunks)",
            upload_id,
            clean_name,
            total_size,
            total_chunks,
        )
        return {
            "upload_id": upload_id,
            "chunk_size": DEFAULT_CHUNK_SIZE_BYTES,
        }

    @staticmethod
    async def save_upload_chunk(
        *,
        upload_id: str,
        chunk_index: int,
        chunk_file: UploadFile,
        user_id: str,
    ) -> int:
        """Persist a single chunk for an active chunked upload session."""
        upload_dir = AttachmentService._get_chunked_upload_dir(upload_id)
        manifest = await asyncio.to_thread(AttachmentService._read_manifest_sync, upload_dir)
        if manifest.get("user_id") != user_id:
            raise ForbiddenError("You do not have access to this upload session")

        total_chunks = int(manifest["total_chunks"])
        if chunk_index < 0 or chunk_index >= total_chunks:
            raise ValidationError(
                f"Chunk index {chunk_index} is out of bounds (expected 0..{total_chunks - 1})"
            )

        chunk_bytes = await chunk_file.read()
        if len(chunk_bytes) == 0:
            raise ValidationError("Upload chunk cannot be empty")
        if len(chunk_bytes) > MAX_CHUNK_SIZE_BYTES:
            raise ValidationError(
                f"Upload chunk exceeds {MAX_CHUNK_SIZE_BYTES // (1024 * 1024)} MB per-chunk limit"
            )

        part_path = upload_dir / f"chunk_{chunk_index:06d}.part"
        tmp_path = upload_dir / f"chunk_{chunk_index:06d}.part.tmp"

        def _write_chunk() -> None:
            tmp_path.write_bytes(chunk_bytes)
            tmp_path.replace(part_path)

        await asyncio.to_thread(_write_chunk)
        return len(chunk_bytes)

    @staticmethod
    async def complete_chunked_upload(
        *,
        upload_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> tuple[AttachmentModel, str]:
        """Assemble all uploaded chunks, upload to R2 via multipart transfer, and create Attachment."""
        upload_dir = AttachmentService._get_chunked_upload_dir(upload_id)
        manifest = await asyncio.to_thread(AttachmentService._read_manifest_sync, upload_dir)
        if manifest.get("user_id") != user_id:
            raise ForbiddenError("You do not have access to this upload session")

        filename = str(manifest["filename"])
        content_type = str(manifest.get("content_type") or "application/octet-stream")
        expected_size = int(manifest["total_size"])
        total_chunks = int(manifest["total_chunks"])

        attachment_id = str(uuid.uuid4())
        safe_filename = sanitize_filename(filename)
        object_key = f"attachments/{attachment_id}/{safe_filename}"
        local_path = AttachmentService.get_local_file_path(object_key)

        def _assemble_chunks() -> int:
            missing = [
                idx
                for idx in range(total_chunks)
                if not (upload_dir / f"chunk_{idx:06d}.part").is_file()
            ]
            if missing:
                preview = ", ".join(str(i) for i in missing[:5])
                raise ValidationError(
                    f"Cannot finalize upload: missing {len(missing)} chunk(s) (e.g. {preview})"
                )

            local_path.parent.mkdir(parents=True, exist_ok=True)
            assembled_size = 0
            with local_path.open("wb") as out_fh:
                for idx in range(total_chunks):
                    part_path = upload_dir / f"chunk_{idx:06d}.part"
                    with part_path.open("rb") as part_fh:
                        while True:
                            buf = part_fh.read(1024 * 1024)
                            if not buf:
                                break
                            out_fh.write(buf)
                            assembled_size += len(buf)
            return assembled_size

        assembled_size = await asyncio.to_thread(_assemble_chunks)
        if assembled_size != expected_size:
            await asyncio.to_thread(local_path.unlink, True)
            raise ValidationError(
                f"Uploaded file size mismatch: expected {expected_size} bytes, got {assembled_size} bytes"
            )

        try:
            await AttachmentService._upload_local_file_to_r2(
                local_path=local_path,
                object_key=object_key,
                content_type=content_type,
                size=assembled_size,
            )
        except Exception:
            await asyncio.to_thread(local_path.unlink, True)
            raise

        attachment = AttachmentModel(
            id=attachment_id,
            key=object_key,
            filename=filename,
            content_type=content_type,
            size=assembled_size,
            claimed_at=None,
        )
        db.add(attachment)
        await db.flush()

        # Clean up temporary chunk directory
        await asyncio.to_thread(shutil.rmtree, upload_dir, True)
        logger.info(
            "Completed chunked upload %s -> attachment %s (%s, %d bytes)",
            upload_id,
            attachment_id,
            filename,
            assembled_size,
        )

        presigned_url = AttachmentService.get_presigned_url(attachment)
        return attachment, presigned_url

    @staticmethod
    async def abort_chunked_upload(
        *,
        upload_id: str,
        user_id: str,
    ) -> None:
        """Abort an in-progress chunked upload and delete temporary chunk files."""
        upload_dir = AttachmentService._get_chunked_upload_dir(upload_id)
        if not upload_dir.exists():
            return
        manifest = await asyncio.to_thread(AttachmentService._read_manifest_sync, upload_dir)
        if manifest.get("user_id") != user_id:
            raise ForbiddenError("You do not have access to this upload session")
        await asyncio.to_thread(shutil.rmtree, upload_dir, True)
        logger.info("Aborted chunked upload %s", upload_id)

    @staticmethod
    async def sweep_expired_chunked_uploads() -> int:
        """Remove abandoned chunked upload directories older than CHUNKED_UPLOAD_TTL_SECONDS."""
        root = AttachmentService._get_chunked_root_dir()

        def _sweep() -> int:
            if not root.is_dir():
                return 0
            now = time.time()
            removed = 0
            for entry in root.iterdir():
                if not entry.is_dir():
                    continue
                try:
                    manifest_path = entry / "manifest.json"
                    created_at = entry.stat().st_mtime
                    if manifest_path.is_file():
                        data = json.loads(manifest_path.read_text(encoding="utf-8"))
                        created_at = float(data.get("created_at", created_at))
                    if now - created_at > CHUNKED_UPLOAD_TTL_SECONDS:
                        shutil.rmtree(entry, ignore_errors=True)
                        removed += 1
                except Exception:
                    continue
            return removed

        removed = await asyncio.to_thread(_sweep)
        if removed:
            logger.info("Swept %d expired chunked upload session(s)", removed)
        return removed

    @staticmethod
    async def get_attachment_bytes(attachment: AttachmentModel) -> bytes:
        """Retrieve full attachment content bytes from verified local cache or R2 cloud storage."""
        local_path = AttachmentService.get_local_file_path(attachment.key)
        expected_size = int(getattr(attachment, "size", 0) or 0)
        if local_path.exists():
            local_size = local_path.stat().st_size
            if local_size > 0 and (expected_size <= 0 or local_size == expected_size):
                return await asyncio.to_thread(local_path.read_bytes)
            if expected_size > 0 and local_size != expected_size:
                logger.warning(
                    "Local cache size mismatch for %s (local=%d, expected=%d); re-fetching full file from R2.",
                    attachment.key,
                    local_size,
                    expected_size,
                )

        s3 = get_s3_client()
        if s3:
            try:

                def _fetch_s3() -> bytes:
                    resp = s3.get_object(Bucket=settings.R2_BUCKET, Key=attachment.key)
                    return resp["Body"].read()

                content = await asyncio.to_thread(_fetch_s3)
                try:
                    local_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp_path = local_path.with_suffix(local_path.suffix + ".tmp")
                    await asyncio.to_thread(tmp_path.write_bytes, content)
                    await asyncio.to_thread(tmp_path.replace, local_path)
                except Exception:
                    pass
                return content
            except Exception as exc:
                logger.error("Failed to fetch attachment from R2: %s (%s)", attachment.key, exc)
                raise NotFoundError(
                    f"Attachment file '{attachment.filename}' could not be fetched from storage."
                )

        if local_path.exists():
            return await asyncio.to_thread(local_path.read_bytes)

        raise NotFoundError(f"Attachment file '{attachment.filename}' was not found in storage.")

    @staticmethod
    def get_local_storage_dir():
        from pathlib import Path

        return Path(__file__).resolve().parent.parent.parent / "uploads"

    @staticmethod
    def get_local_file_path(
        object_key: str,
        allowed_prefixes: tuple[str, ...] | None = None,
    ):
        from novelova_core.exceptions import ForbiddenError

        normalized_key = object_key.replace("\\", "/").lstrip("/")
        if allowed_prefixes and not any(normalized_key.startswith(p) for p in allowed_prefixes):
            raise ForbiddenError("Access to requested storage path is forbidden")

        base_dir = AttachmentService.get_local_storage_dir().resolve()
        target_path = (base_dir / normalized_key).resolve()
        if not target_path.is_relative_to(base_dir):
            raise ForbiddenError("Invalid storage key path")
        return target_path

    @staticmethod
    def get_presigned_url(
        attachment: AttachmentModel,
        expires_in: int = 3600,
    ) -> str:
        """Generate a presigned GET URL with fast in-memory caching or local content URL for an attachment."""
        from app.core.storage import get_cached_presigned_url

        if settings.is_r2_configured:
            cached_url = get_cached_presigned_url(attachment.key, expires_in=expires_in)
            if cached_url:
                return cached_url

        # In local offline mode, return local API content URL
        return f"{settings.API_V1_STR}/attachments/{attachment.id}/content"

    @staticmethod
    async def get_attachment_by_id(
        attachment_id: str,
        db: AsyncSession,
    ) -> AttachmentModel | None:
        """Fetch attachment by its ID."""
        result = await db.execute(
            select(AttachmentModel).where(AttachmentModel.id == attachment_id)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def claim_attachment(
        attachment_id: str,
        db: AsyncSession,
    ) -> AttachmentModel:
        """Claim an attachment, setting claimed_at to current UTC timestamp."""
        attachment = await AttachmentService.get_attachment_by_id(attachment_id, db)
        if not attachment:
            raise NotFoundError(f"Attachment '{attachment_id}' not found")

        if attachment.claimed_at is None:
            attachment.claimed_at = datetime.now(UTC)
            attachment.updated_at = datetime.now(UTC)
            await db.flush()
            logger.info("Claimed attachment: %s", attachment_id)

        return attachment
