import asyncio
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.config import settings
from app.core.security import decrypt_secret
from app.db.session import get_session_factory
from app.models.chapter import ChapterModel
from app.models.colab_account import ColabAccountModel
from app.models.kaggle_account import KaggleAccountModel
from app.models.project import ProjectModel
from app.models.user import UserModel
from app.services.colab_account import verify_colab_credentials
from app.services.colab_worker import ColabWorkerService
from app.services.kaggle_account import check_kaggle_gpu_quota
from novelova_core.exceptions import AppError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

logger = setup_logger("novelova.compute_pool")

MAX_LANES_PER_ACCOUNT = 2
MAX_COLAB_LANES_PER_ACCOUNT = max(
    1, min(4, int(os.environ.get("NOVELOVA_MAX_COLAB_LANES_PER_ACCOUNT", "1")))
)
MAX_CHAPTERS_PER_LANE = 30
MAX_CHAPTERS_PER_KAGGLE_LANE = 30
KAGGLE_STATUS_POLL_INTERVAL_SECONDS = 60.0
KAGGLE_QUEUE_TIMEOUT_SECONDS = 1200.0  # 20 minutes: stop & re-push queued Kaggle kernels every 20m
MAX_KAGGLE_QUEUE_REPUSHES = 6
COLAB_R2_ACTIVITY_POLL_INTERVAL_SECONDS = 60.0
COLAB_DEAD_VM_SILENCE_SECONDS = 240.0  # 4 minutes of R2 silence after active uploads -> dead VM
COLAB_BOOT_STALL_SECONDS = 600.0  # 10 minutes with zero R2 segments uploaded -> boot stall

_QUOTA_ERROR_KEYWORDS = (
    "quota",
    "exhausted",
    "30h",
    "compute unit",
    "insufficient",
    "429",
    "402",
    "rate limit",
    "no backend",
    "weekly limit",
    "usage limit",
)


def is_quota_exhaustion_error(error: BaseException | str | None) -> bool:
    """Return True if an exception or error message indicates Kaggle/Colab quota exhaustion."""
    if error is None:
        return False
    if isinstance(error, AppError) and error.code in (
        "KAGGLE_GPU_QUOTA_EXHAUSTED",
        "COLAB_QUOTA_EXHAUSTED",
        "ALL_QUOTAS_EXHAUSTED",
    ):
        return True
    msg = str(error).lower()
    return any(kw in msg for kw in _QUOTA_ERROR_KEYWORDS)


@dataclass
class ComputeAccountRef:
    """Provider-agnostic handle to an active Kaggle or Colab account in priority order."""

    provider: Literal["kaggle", "colab"]
    account_id: str
    label: str
    priority: int
    account_obj: Any = None


@dataclass
class ComputeLaneSlot:
    """A single execution lane belonging to a Kaggle or Colab account."""

    lane_index: int
    provider: Literal["kaggle", "colab"]
    account_id: str
    label: str
    slot_in_account: int  # 0 or 1
    account_obj: Any = None


@dataclass
class LaneAssignment:
    lane: ComputeLaneSlot
    chapters: list[Any]


@dataclass
class ActiveLaneTrack:
    job_id: str
    lane: ComputeLaneSlot
    chapter_ids: list[str]
    colab_endpoint: str | None = None
    kernel_ref: str | None = None
    dispatched_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    repush_count: int = 0
    last_queue_check_at: datetime | None = None
    last_r2_check_at: datetime | None = None
    last_completed_count: int = 0
    last_progress_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class BatchCoordinatorState:
    project_id: str
    user_id: str | None
    allow_dev_offline: bool
    preferred_tts_model: str | None
    cache_to_dataset: bool
    all_target_chapter_ids: list[str]
    overflow_chapter_ids: list[str] = field(default_factory=list)
    active_lanes: dict[str, ActiveLaneTrack] = field(default_factory=dict)  # job_id -> track
    exhausted_account_keys: set[tuple[str, str]] = field(default_factory=set)  # (provider, id)
    single_slot_account_keys: set[tuple[str, str]] = field(default_factory=set)  # (provider, id)
    quota_exhausted: bool = False
    remaining_chapters: int = 0
    error_message: str | None = None
    cancelled: bool = False


# Active background coordinators keyed by project_id
ACTIVE_BATCH_COORDINATORS: dict[str, asyncio.Task] = {}
BATCH_COORDINATOR_STATES: dict[str, BatchCoordinatorState] = {}


def build_unified_lanes(
    kaggle_accounts: list[KaggleAccountModel],
    colab_accounts: list[ColabAccountModel],
    max_lanes_per_account: int = MAX_LANES_PER_ACCOUNT,
    max_colab_lanes_per_account: int | None = None,
) -> list[ComputeLaneSlot]:
    """
    Build unified execution lanes in strict provider priority order:
      Kaggle 1 (L1, L2) -> Kaggle 2 (L1, L2) -> ... -> Colab 1 (L1..) -> Colab 2 (L1..) -> ...
    """
    ordered_accounts: list[ComputeAccountRef] = []
    for acc in kaggle_accounts:
        ordered_accounts.append(
            ComputeAccountRef(
                provider="kaggle",
                account_id=acc.id,
                label=acc.username,
                priority=acc.priority,
                account_obj=acc,
            )
        )
    for acc in colab_accounts:
        ordered_accounts.append(
            ComputeAccountRef(
                provider="colab",
                account_id=acc.id,
                label=acc.label,
                priority=acc.priority,
                account_obj=acc,
            )
        )

    colab_cap = (
        max_colab_lanes_per_account
        if max_colab_lanes_per_account is not None
        else max_lanes_per_account
    )
    lanes: list[ComputeLaneSlot] = []
    lane_idx = 0
    for acc_ref in ordered_accounts:
        per_acc = colab_cap if acc_ref.provider == "colab" else max_lanes_per_account
        for slot in range(per_acc):
            lanes.append(
                ComputeLaneSlot(
                    lane_index=lane_idx,
                    provider=acc_ref.provider,
                    account_id=acc_ref.account_id,
                    label=acc_ref.label,
                    slot_in_account=slot,
                    account_obj=acc_ref.account_obj,
                )
            )
            lane_idx += 1
    return lanes


def distribute_chapters_round_robin(
    chapters: list[Any],
    lanes: list[ComputeLaneSlot],
    max_chapters_per_lane: int = MAX_CHAPTERS_PER_LANE,
    max_chapters_per_kaggle_lane: int | None = None,
) -> tuple[list[LaneAssignment], list[Any]]:
    """
    Interleave chapters across ALL available lanes in unified round-robin order
    with per-provider chapter caps (`max_chapters_per_kaggle_lane` for dual-GPU T4 x2
    Kaggle lanes, `max_chapters_per_lane` for single-GPU Colab lanes).
    """
    if not chapters or not lanes:
        return [], list(chapters)

    num_lanes = min(len(lanes), len(chapters))
    active_lanes = lanes[:num_lanes]
    k_cap = (
        max_chapters_per_kaggle_lane
        if max_chapters_per_kaggle_lane is not None
        else max_chapters_per_lane
    )
    lane_caps = [
        k_cap if lane.provider == "kaggle" else max_chapters_per_lane for lane in active_lanes
    ]
    buckets: list[list[Any]] = [[] for _ in range(num_lanes)]
    overflow_chapters: list[Any] = []
    cursor = 0

    for ch in chapters:
        placed = False
        for _ in range(num_lanes):
            slot = cursor % num_lanes
            cursor += 1
            if len(buckets[slot]) < lane_caps[slot]:
                buckets[slot].append(ch)
                placed = True
                break
        if not placed:
            overflow_chapters.append(ch)

    assignments = [
        LaneAssignment(lane=active_lanes[i], chapters=buckets[i])
        for i in range(num_lanes)
        if buckets[i]
    ]
    return assignments, overflow_chapters


async def probe_available_compute_accounts(
    user_id: str | None,
    db: AsyncSession,
    allow_dev_offline: bool = False,
    exclude_keys: set[tuple[str, str]] | None = None,
) -> tuple[list[KaggleAccountModel], list[ColabAccountModel], list[str], int]:
    """
    Query and probe active Kaggle and Colab accounts in strict priority order:
      Kaggle (priority asc, created_at asc) -> Colab (priority asc, created_at asc).

    Returns `(available_kaggle, available_colab, exhaustion_reasons, total_configured_count)`.
    """
    excluded = exclude_keys or set()

    kaggle_rows = list(
        (
            await db.execute(
                select(KaggleAccountModel)
                .where(KaggleAccountModel.user_id == user_id)
                .order_by(KaggleAccountModel.priority.asc(), KaggleAccountModel.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    colab_rows = list(
        (
            await db.execute(
                select(ColabAccountModel)
                .where(ColabAccountModel.user_id == user_id)
                .order_by(ColabAccountModel.priority.asc(), ColabAccountModel.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    total_configured = len(kaggle_rows) + len(colab_rows)
    available_kaggle: list[KaggleAccountModel] = []
    available_colab: list[ColabAccountModel] = []
    exhaustion_reasons: list[str] = []

    # 1. Probe Kaggle accounts first (provider priority #1)
    for acc in kaggle_rows:
        if not acc.is_active or acc.status == "failed" or ("kaggle", acc.id) in excluded:
            continue
        raw_key = decrypt_secret(acc.encrypted_key)
        is_dummy = (
            raw_key.startswith("KGAT_testdummy") or "dummy" in raw_key.lower() or allow_dev_offline
        )
        if is_dummy:
            available_kaggle.append(acc)
            continue

        if acc.status == "exhausted":
            reset_hint = (
                f" (resets {acc.estimated_reset_at.strftime('%Y-%m-%d %H:%M UTC')})"
                if acc.estimated_reset_at
                else ""
            )
            exhaustion_reasons.append(
                f"Kaggle @{acc.username}: {acc.total_hours_used}h/30h used{reset_hint}"
            )
            continue

        try:
            probe = await check_kaggle_gpu_quota(acc.username, raw_key)
            acc.total_hours_used = probe["hours_used"]
            if probe.get("quota_refresh_time"):
                try:
                    acc.estimated_reset_at = datetime.fromisoformat(
                        probe["quota_refresh_time"].replace("Z", "+00:00")
                    )
                except Exception:
                    pass

            if probe["is_exhausted"]:
                acc.status = "exhausted"
                acc.exhausted_at = datetime.now(UTC)
                await db.commit()
                reset_str = (
                    f" (resets {probe['quota_refresh_time'][:10]})"
                    if probe.get("quota_refresh_time")
                    else ""
                )
                exhaustion_reasons.append(
                    f"Kaggle @{acc.username}: {probe['hours_used']}h/{probe['hours_allowed']}h used{reset_str}"
                )
                continue

            if acc.status != "in_use":
                acc.status = "available"
            available_kaggle.append(acc)
        except AppError as exc:
            if exc.code == "INVALID_KAGGLE_CREDENTIALS":
                acc.status = "failed"
                await db.commit()
                exhaustion_reasons.append(f"Kaggle @{acc.username}: Invalid credentials")
                continue
            logger.warning("Kaggle probe warning for @%s: %s", acc.username, exc)
            available_kaggle.append(acc)

    # 2. Probe Google Colab accounts second (provider priority #2)
    for acc in colab_rows:
        if not acc.is_active or acc.status == "failed" or ("colab", acc.id) in excluded:
            continue

        if allow_dev_offline:
            available_colab.append(acc)
            continue

        try:
            raw_json = decrypt_secret(acc.encrypted_credentials)
            probe = await verify_colab_credentials(label=acc.label, raw_json=raw_json)
            if not probe.get("success"):
                if is_quota_exhaustion_error(probe.get("message")):
                    acc.status = "exhausted"
                    acc.compute_units_balance = 0.0
                    await db.commit()
                    exhaustion_reasons.append(f"Colab '{acc.label}': {probe.get('message')}")
                else:
                    logger.warning(
                        "Colab probe warning for '%s': %s", acc.label, probe.get("message")
                    )
                continue

            balance = float(probe.get("compute_units_balance") or 0.0)
            acc.compute_units_balance = balance
            acc.usage_rate = float(probe.get("usage_rate") or 0.0)
            acc.active_assignments = int(probe.get("active_assignments") or 0)

            if balance <= 0.0:
                acc.status = "exhausted"
                await db.commit()
                exhaustion_reasons.append(f"Colab '{acc.label}': 0.00 CU remaining")
                continue

            if acc.status != "in_use":
                acc.status = "available"
            available_colab.append(acc)
        except Exception as exc:
            logger.warning("Colab probe warning for '%s': %s", acc.label, exc)

    return available_kaggle, available_colab, exhaustion_reasons, total_configured


async def dispatch_single_lane(
    *,
    lane: ComputeLaneSlot,
    chapters: list[ChapterModel],
    project: ProjectModel,
    user: UserModel,
    allow_dev_offline: bool,
    preferred_tts_model: str | None,
    cache_to_dataset: bool,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Dispatch a single lane's chapters (max 10) to either Kaggle or server-side Colab."""
    from app.services.kaggle_worker import KaggleWorkerService, build_kaggle_worker_script

    job_id = job_id or str(uuid.uuid4())

    if lane.provider == "kaggle":
        res = await KaggleWorkerService.dispatch_worker(
            user=user,
            account=lane.account_obj,
            project=project,
            chapters=chapters,
            allow_dev_offline=allow_dev_offline,
            tts_model_override=preferred_tts_model,
            lane_index=lane.lane_index,
            cache_to_dataset=cache_to_dataset,
            job_id=job_id,
        )
        return {
            "job_id": res.get("job_id") or job_id,
            "provider": "kaggle",
            "colab_endpoint": None,
            "kernel_ref": res.get("kernel_ref"),
        }

    # Provider == "colab": server-side Colab GPU runtime dispatch using the same R2 protocol
    tts_model = (
        preferred_tts_model.strip().lower()
        if preferred_tts_model
        else KaggleWorkerService.get_user_tts_model(user)
    )
    await KaggleWorkerService.create_job_manifest(
        project=project,
        tts_model=tts_model,
        job_id=job_id,
        chapters=chapters,
        lane_index=lane.lane_index,
    )

    if allow_dev_offline or tts_model == "system-native":
        asyncio.create_task(
            KaggleWorkerService._simulate_worker_execution(
                job_id, project, chapters, tts_model, lane.account_id
            )
        )
        return {
            "job_id": job_id,
            "provider": "colab",
            "colab_endpoint": None,
        }

    script_content = build_kaggle_worker_script(
        job_id=job_id,
        project_id=project.id,
        tts_model=tts_model,
        r2_endpoint=settings.r2_effective_endpoint,
        r2_bucket=settings.R2_BUCKET,
        r2_access_key=settings.R2_ACCESS_KEY_ID,
        r2_secret_key=settings.R2_SECRET_ACCESS_KEY,
        cache_to_dataset=False,
    )
    if lane.slot_in_account > 0:
        # Stagger concurrent Colab Pro runtime launches on the same account so slot 0 provisions
        # first and slot 1+ never races or kills an already-running notebook on HTTP 412.
        await asyncio.sleep(2.0 * lane.slot_in_account)
    runtime = await ColabWorkerService.provision_gpu_runtime(
        account=lane.account_obj,
        allow_release_stale=(lane.slot_in_account == 0),
    )
    endpoint = runtime["endpoint"]
    try:
        await ColabWorkerService.upload_and_launch_script(
            runtime=runtime,
            script_source=script_content,
            remote_filename=f"novelova_batch_{job_id[:8]}.py",
        )
    except Exception:
        await ColabWorkerService.unassign_runtime(lane.account_obj, endpoint)
        raise

    return {
        "job_id": job_id,
        "provider": "colab",
        "colab_endpoint": endpoint,
    }


async def _mark_account_exhausted(
    db: AsyncSession,
    provider: Literal["kaggle", "colab"],
    account_id: str,
) -> None:
    if provider == "kaggle":
        acc = await db.get(KaggleAccountModel, account_id)
        if acc:
            acc.status = "exhausted"
            acc.exhausted_at = datetime.now(UTC)
            await db.commit()
    else:
        acc = await db.get(ColabAccountModel, account_id)
        if acc:
            acc.status = "exhausted"
            acc.compute_units_balance = 0.0
            await db.commit()


async def _release_account_if_idle(
    db: AsyncSession,
    state: BatchCoordinatorState,
    provider: Literal["kaggle", "colab"],
    account_id: str,
) -> None:
    still_busy = any(
        t.lane.provider == provider and t.lane.account_id == account_id
        for t in state.active_lanes.values()
    )
    if still_busy or (provider, account_id) in state.exhausted_account_keys:
        return
    if provider == "kaggle":
        acc = await db.get(KaggleAccountModel, account_id)
        if acc and acc.status == "in_use":
            acc.status = "available"
            await db.commit()
    else:
        acc = await db.get(ColabAccountModel, account_id)
        if acc and acc.status == "in_use":
            acc.status = "available"
            await db.commit()


async def _select_next_available_lane(
    state: BatchCoordinatorState,
    db: AsyncSession,
) -> ComputeLaneSlot | None:
    """
    Pick the next available lane with free capacity (< MAX_LANES_PER_ACCOUNT active lanes)
    strictly following provider priority: Kaggle 1 -> Kaggle 2 -> Colab 1 -> Colab 2.
    """
    avail_kaggle, avail_colab, _, _ = await probe_available_compute_accounts(
        user_id=state.user_id,
        db=db,
        allow_dev_offline=state.allow_dev_offline,
        exclude_keys=state.exhausted_account_keys,
    )
    lanes = build_unified_lanes(
        avail_kaggle,
        avail_colab,
        max_lanes_per_account=MAX_LANES_PER_ACCOUNT,
        max_colab_lanes_per_account=MAX_COLAB_LANES_PER_ACCOUNT,
    )
    # Count currently active lanes & occupied slots per (provider, account_id)
    active_counts: dict[tuple[str, str], int] = {}
    active_slots: set[tuple[str, str, int]] = set()
    for t in state.active_lanes.values():
        key = (t.lane.provider, t.lane.account_id)
        active_counts[key] = active_counts.get(key, 0) + 1
        active_slots.add((t.lane.provider, t.lane.account_id, t.lane.slot_in_account))

    for lane in lanes:
        key = (lane.provider, lane.account_id)
        if key in state.single_slot_account_keys:
            cap = 1
        else:
            cap = MAX_COLAB_LANES_PER_ACCOUNT if lane.provider == "colab" else MAX_LANES_PER_ACCOUNT
        if active_counts.get(key, 0) < cap and (
            lane.provider,
            lane.account_id,
            lane.slot_in_account,
        ) not in active_slots:
            return lane
    return None


async def handle_complete_quota_exhaustion(
    state: BatchCoordinatorState,
    unfinished_chapter_ids: list[str],
    db: AsyncSession,
) -> str:
    """
    Preserve all completed chapters, mark remaining chapters with a clear exhaustion error,
    and record the final exhaustion summary on `state`.
    """
    completed_count = max(0, len(state.all_target_chapter_ids) - len(unfinished_chapter_ids))
    remaining_count = len(unfinished_chapter_ids)
    msg = (
        f"All Kaggle and Colab quotas are exhausted. "
        f"{remaining_count} chapter(s) remain unfinished ({completed_count} completed and preserved)."
    )
    state.quota_exhausted = True
    state.remaining_chapters = remaining_count
    state.error_message = msg

    if unfinished_chapter_ids:
        rows = list(
            (
                await db.execute(
                    select(ChapterModel).where(ChapterModel.id.in_(unfinished_chapter_ids))
                )
            )
            .scalars()
            .all()
        )
        for ch in rows:
            if ch.audio_job_status != "complete":
                ch.audio_job_status = "failed"
                ch.audio_job_error = msg
        await db.commit()

    logger.error("Batch synthesis halted for project %s: %s", state.project_id, msg)
    return msg


async def check_kaggle_kernel_status(
    account: KaggleAccountModel,
    kernel_ref: str,
) -> str:
    """Query Kaggle API for a pushed kernel's status (e.g. 'queued', 'running', 'complete', 'error')."""
    raw_key = decrypt_secret(account.encrypted_key)
    if raw_key.startswith("KGAT_testdummy") or "dummy" in raw_key.lower():
        return "running"

    def _sync_status() -> str:
        from app.core.kaggle_auth import kaggle_authenticated_api

        with kaggle_authenticated_api(account.username, raw_key) as api:
            res = api.kernels_status(kernel_ref)
            raw_status = res.get("status") if isinstance(res, dict) else getattr(res, "status", "")
            status_str = getattr(raw_status, "name", None) or str(raw_status or "")
            return status_str.rsplit(".", 1)[-1].strip().lower()

    try:
        return await asyncio.to_thread(_sync_status)
    except Exception as exc:
        err_l = str(exc).lower()
        if "404" in err_l or "not found" in err_l:
            return "not_found"
        logger.debug("Kaggle kernels_status check warning for %s: %s", kernel_ref, exc)
        return ""


async def cancel_kaggle_kernel(
    account: KaggleAccountModel,
    kernel_ref: str,
) -> bool:
    """Delete/cancel a queued or orphaned one-shot Kaggle kernel directly on Kaggle's servers."""
    if not kernel_ref or "/" not in kernel_ref:
        return False
    raw_key = decrypt_secret(account.encrypted_key)
    if raw_key.startswith("KGAT_testdummy") or "dummy" in raw_key.lower():
        return True

    def _sync_delete() -> bool:
        import json as _json
        import os as _os
        import tempfile as _tempfile
        from app.core.kaggle_auth import kaggle_authenticated_api

        owner_slug, kernel_slug = kernel_ref.split("/", 1)
        with kaggle_authenticated_api(account.username, raw_key) as api:
            # 1. Push a 1-line CPU-only no-op to the SAME slug first so Kaggle cancels/supersedes
            #    any queued GPU run on that slug before deleting the kernel.
            try:
                with _tempfile.TemporaryDirectory() as tmp_dir:
                    script_path = _os.path.join(tmp_dir, "cancel.py")
                    with open(script_path, "w", encoding="utf-8") as sf:
                        sf.write("print('cancelled by novelova watchdog')\n")
                    meta = {
                        "id": kernel_ref,
                        "title": kernel_slug,
                        "code_file": "cancel.py",
                        "language": "python",
                        "kernel_type": "script",
                        "is_private": True,
                        "enable_gpu": False,
                        "enable_tpu": False,
                        "enable_internet": False,
                        "dataset_sources": [],
                        "competition_sources": [],
                        "kernel_sources": [],
                    }
                    with open(_os.path.join(tmp_dir, "kernel-metadata.json"), "w", encoding="utf-8") as mf:
                        _json.dump(meta, mf)
                    api.kernels_push(tmp_dir)
            except Exception as push_exc:
                logger.debug("Kaggle CPU no-op supersede notice for %s: %s", kernel_ref, push_exc)

            # 2. Delete the kernel metadata cleanly
            api.kernels_delete(kernel_ref, no_confirm=True)
            return True

    try:
        ok = await asyncio.to_thread(_sync_delete)
        logger.info("Deleted/cancelled stuck Kaggle kernel %s on Kaggle servers", kernel_ref)
        return ok
    except Exception as exc:
        logger.warning("Kaggle kernels_delete notice for %s: %s", kernel_ref, exc)
        return False


async def run_batch_coordinator(
    state: BatchCoordinatorState,
    poll_interval: float = 5.0,
    queue_timeout_seconds: float = KAGGLE_QUEUE_TIMEOUT_SECONDS,
) -> None:
    """
    Background coordinator that:
      1. Monitors active Kaggle & Colab lanes.
      2. Detects Kaggle lanes stuck in `queued` for > 5 minutes, cancels them, and re-pushes
         with a fresh job_id (up to MAX_KAGGLE_QUEUE_REPUSHES, then fails over to next account).
      3. Always unassigns finished/failed Colab runtimes so compute units never leak.
      4. Automatically reassigns unfinished chapters when an account exhausts its quota
         (Kaggle 1 -> Kaggle 2 -> Colab 1 -> Colab 2), respecting MAX_CHAPTERS_PER_LANE=10.
      5. Dispatches queued overflow waves (for > 10*num_lanes chapters) as lanes free up.
      6. Halts cleanly with `ALL_QUOTAS_EXHAUSTED` + remaining chapter count if all accounts exhaust.
    """
    from app.services.kaggle_worker import KaggleWorkerService

    factory = get_session_factory()
    gap_audit_passes = 0
    try:
        while not state.cancelled and (state.active_lanes or state.overflow_chapter_ids):
            await asyncio.sleep(poll_interval)
            if state.cancelled:
                break

            async with factory() as db:
                finished_job_ids: list[str] = []
                requeue_chapter_ids: list[str] = []
                repushed_lanes: list[tuple[str, ActiveLaneTrack]] = []
                now = datetime.now(UTC)

                for job_id, track in list(state.active_lanes.items()):
                    ch_rows = list(
                        (
                            await db.execute(
                                select(
                                    ChapterModel.id,
                                    ChapterModel.audio_job_status,
                                    ChapterModel.audio_job_error,
                                ).where(ChapterModel.id.in_(track.chapter_ids))
                            )
                        ).all()
                    )
                    still_running = any(r[1] in ("generating", "queued") for r in ch_rows)
                    completed_in_lane = sum(1 for r in ch_rows if r[1] == "complete")

                    if still_running:
                        if completed_in_lane > track.last_completed_count:
                            track.last_completed_count = completed_in_lane
                            track.last_progress_at = now

                        # Poll Kaggle kernel status periodically (every 60s) when no chapters have
                        # completed yet or right before the 18-min stall watchdog fires.
                        # IMPORTANT: Kaggle's public API (`kernels_delete`) cannot stop a queued
                        # batch session — cancelling & re-pushing while `queued` creates zombie
                        # Active Events that block the account's 2 GPU slots and resets FIFO rank.
                        # Therefore:
                        #   - `queued` -> keep alive and reset `last_progress_at` so stall watchdog
                        #     only measures time spent actually `running`.
                        #   - terminal (`error`/`cancelled`/`complete`/`not_found`) -> immediately
                        #     recycle lane and requeue unfinished chapters.
                        stall_elapsed_s = (now - track.last_progress_at).total_seconds()
                        stall_limit_s = 1080.0  # 18 minutes without progress while running
                        kaggle_status: str | None = None

                        if (
                            not state.allow_dev_offline
                            and track.lane.provider == "kaggle"
                            and track.kernel_ref
                        ):
                            should_check_status = stall_elapsed_s >= stall_limit_s or (
                                completed_in_lane == 0
                                and (
                                    track.last_queue_check_at is None
                                    or (now - track.last_queue_check_at).total_seconds()
                                    >= min(
                                        KAGGLE_STATUS_POLL_INTERVAL_SECONDS, queue_timeout_seconds
                                    )
                                )
                            )
                            if should_check_status:
                                track.last_queue_check_at = now
                                k_acc = await db.get(KaggleAccountModel, track.lane.account_id)
                                if k_acc:
                                    kaggle_status = await check_kaggle_kernel_status(
                                        k_acc, track.kernel_ref
                                    )
                                    if kaggle_status in (
                                        "error",
                                        "cancelled",
                                        "cancel_acknowledged",
                                        "complete",
                                        "not_found",
                                    ):
                                        unfinished_ids = [
                                            r[0] for r in ch_rows if r[1] != "complete"
                                        ]
                                        logger.warning(
                                            "Kaggle lane job %s (%s) terminated with status '%s' (%d unfinished) — failing over to next available lane.",
                                            job_id[:8],
                                            track.kernel_ref,
                                            kaggle_status,
                                            len(unfinished_ids),
                                        )
                                        finished_job_ids.append(job_id)
                                        requeue_chapter_ids.extend(unfinished_ids)
                                        continue
                                    if kaggle_status == "queued":
                                        queue_elapsed_s = (now - track.dispatched_at).total_seconds()
                                        if queue_elapsed_s < queue_timeout_seconds:
                                            # Still within the 20-min queue window — pause running-stall clock
                                            track.last_progress_at = now
                                            continue

                                        # Stuck in 'queued' >= 20 minutes -> stop (CPU no-op + delete) & re-push!
                                        logger.warning(
                                            "Kaggle lane job %s (%s) stuck in 'queued' for %.0fs — cancelling and re-pushing (attempt %d/%d).",
                                            job_id[:8],
                                            track.kernel_ref,
                                            queue_elapsed_s,
                                            track.repush_count + 1,
                                            MAX_KAGGLE_QUEUE_REPUSHES,
                                        )
                                        await KaggleWorkerService.cancel_job(job_id)
                                        await cancel_kaggle_kernel(k_acc, track.kernel_ref)
                                        unfinished_ids = [r[0] for r in ch_rows if r[1] != "complete"]

                                        if track.repush_count < MAX_KAGGLE_QUEUE_REPUSHES and unfinished_ids:
                                            project = await db.get(ProjectModel, state.project_id)
                                            user_obj = (
                                                await db.get(UserModel, state.user_id)
                                                if state.user_id
                                                else None
                                            ) or UserModel(
                                                id=state.user_id or "system",
                                                email="",
                                                password_hash="",
                                                handle="",
                                            )
                                            repush_chapters = list(
                                                (
                                                    await db.execute(
                                                        select(ChapterModel)
                                                        .where(ChapterModel.id.in_(unfinished_ids))
                                                        .options(selectinload(ChapterModel.segments))
                                                        .order_by(ChapterModel.chapter_number.asc())
                                                    )
                                                )
                                                .scalars()
                                                .all()
                                            )
                                            if project and repush_chapters:
                                                new_job_id = str(uuid.uuid4())
                                                for ch in repush_chapters:
                                                    ch.audio_job_id = new_job_id
                                                    ch.audio_job_status = "generating"
                                                    ch.audio_job_error = None
                                                await db.commit()

                                                track.lane.account_obj = k_acc
                                                try:
                                                    disp = await dispatch_single_lane(
                                                        lane=track.lane,
                                                        chapters=repush_chapters,
                                                        project=project,
                                                        user=user_obj,
                                                        allow_dev_offline=state.allow_dev_offline,
                                                        preferred_tts_model=state.preferred_tts_model,
                                                        cache_to_dataset=state.cache_to_dataset,
                                                        job_id=new_job_id,
                                                    )
                                                    actual_jid = disp["job_id"]
                                                    repushed_lanes.append(
                                                        (
                                                            job_id,
                                                            ActiveLaneTrack(
                                                                job_id=actual_jid,
                                                                lane=track.lane,
                                                                chapter_ids=[c.id for c in repush_chapters],
                                                                colab_endpoint=None,
                                                                kernel_ref=disp.get("kernel_ref"),
                                                                dispatched_at=now,
                                                                last_progress_at=now,
                                                                repush_count=track.repush_count + 1,
                                                            ),
                                                        )
                                                    )
                                                    continue
                                                except Exception as exc:
                                                    if is_quota_exhaustion_error(exc):
                                                        state.exhausted_account_keys.add(("kaggle", k_acc.id))
                                                        await _mark_account_exhausted(db, "kaggle", k_acc.id)
                                                    else:
                                                        logger.warning(
                                                            "Re-push failed for %s: %s — failing over %d chapter(s).",
                                                            track.kernel_ref,
                                                            exc,
                                                            len(unfinished_ids),
                                                        )
                                                    finished_job_ids.append(job_id)
                                                    requeue_chapter_ids.extend(unfinished_ids)
                                                    continue
                                        else:
                                            logger.warning(
                                                "Kaggle lane %s stayed queued after %d re-push(es); failing over %d chapter(s).",
                                                track.kernel_ref,
                                                MAX_KAGGLE_QUEUE_REPUSHES,
                                                len(unfinished_ids),
                                            )
                                            finished_job_ids.append(job_id)
                                            requeue_chapter_ids.extend(unfinished_ids)
                                            continue

                        # Fast dead-VM detection for Colab lanes (poll R2 segment activity every 60s):
                        # - If segments were uploaded and then R2 goes silent for >= 4 min, the VM crashed/OOM'd -> recycle immediately.
                        # - If zero segments were uploaded for >= 10 min after dispatch -> boot/install hung -> recycle immediately.
                        # - If a segment uploaded within < 4 min -> advance last_progress_at so long chapters are NEVER killed.
                        if (
                            not state.allow_dev_offline
                            and track.lane.provider == "colab"
                            and (now - track.dispatched_at).total_seconds() >= COLAB_DEAD_VM_SILENCE_SECONDS
                            and (
                                track.last_r2_check_at is None
                                or (now - track.last_r2_check_at).total_seconds()
                                >= COLAB_R2_ACTIVITY_POLL_INTERVAL_SECONDS
                            )
                        ):
                            track.last_r2_check_at = now
                            try:
                                last_r2_at, seg_cnt = await KaggleWorkerService.get_job_last_activity_utc(job_id)
                            except Exception:
                                last_r2_at, seg_cnt = None, 0

                            dead_reason: str | None = None
                            if last_r2_at is not None and seg_cnt > 0:
                                idle_since_r2 = (now - last_r2_at).total_seconds()
                                if idle_since_r2 < COLAB_DEAD_VM_SILENCE_SECONDS:
                                    if last_r2_at > track.last_progress_at:
                                        track.last_progress_at = last_r2_at
                                else:
                                    dead_reason = (
                                        f"R2 silent for {idle_since_r2:.0f}s after {seg_cnt} uploaded segment(s)"
                                    )
                            elif (now - track.dispatched_at).total_seconds() >= COLAB_BOOT_STALL_SECONDS:
                                dead_reason = (
                                    f"0 R2 segments uploaded after {(now - track.dispatched_at).total_seconds():.0f}s since dispatch"
                                )

                            if dead_reason:
                                unfinished_ids = [r[0] for r in ch_rows if r[1] != "complete"]
                                logger.warning(
                                    "Fast dead-VM watchdog: colab lane '%s' (job %s, %d/%d done) %s — recycling lane and requeuing %d unfinished chapter(s).",
                                    track.lane.label,
                                    job_id[:8],
                                    completed_in_lane,
                                    len(track.chapter_ids),
                                    dead_reason,
                                    len(unfinished_ids),
                                )
                                await KaggleWorkerService.cancel_job(job_id)
                                if track.colab_endpoint:
                                    colab_acc = await db.get(ColabAccountModel, track.lane.account_id)
                                    if colab_acc:
                                        await ColabWorkerService.unassign_runtime(
                                            colab_acc, track.colab_endpoint
                                        )
                                finished_job_ids.append(job_id)
                                requeue_chapter_ids.extend(unfinished_ids)
                                continue

                        # Universal stall/preemption watchdog for Colab & actively-running Kaggle lanes:
                        # 18 min (1080s) without a completed chapter -> check live R2 segment uploads first
                        # so long 2,500-3,500 word chapters (especially 2-way T4) are NEVER killed mid-chapter.
                        if not state.allow_dev_offline and stall_elapsed_s >= stall_limit_s:
                            try:
                                last_r2_at, seg_cnt = await KaggleWorkerService.get_job_last_activity_utc(job_id)
                            except Exception:
                                last_r2_at, seg_cnt = None, 0
                            if last_r2_at is not None and seg_cnt > 0:
                                idle_since_r2 = (now - last_r2_at).total_seconds()
                                if idle_since_r2 < COLAB_DEAD_VM_SILENCE_SECONDS:
                                    track.last_progress_at = last_r2_at
                                    logger.info(
                                        "Stall watchdog deferred for %s lane '%s' (job %s): active R2 segment upload %.0fs ago (%d segs uploaded).",
                                        track.lane.provider,
                                        track.lane.label,
                                        job_id[:8],
                                        idle_since_r2,
                                        seg_cnt,
                                    )
                                    continue

                            unfinished_ids = [r[0] for r in ch_rows if r[1] != "complete"]
                            logger.warning(
                                "Stall/preemption watchdog: %s lane '%s' (job %s, status=%s) had no chapter progress for %.0fs (%d/%d done) — recycling lane and requeuing %d unfinished chapter(s).",
                                track.lane.provider,
                                track.lane.label,
                                job_id[:8],
                                kaggle_status or "running",
                                stall_elapsed_s,
                                completed_in_lane,
                                len(track.chapter_ids),
                                len(unfinished_ids),
                            )
                            await KaggleWorkerService.cancel_job(job_id)
                            if track.lane.provider == "colab" and track.colab_endpoint:
                                colab_acc = await db.get(ColabAccountModel, track.lane.account_id)
                                if colab_acc:
                                    await ColabWorkerService.unassign_runtime(
                                        colab_acc, track.colab_endpoint
                                    )
                            elif track.lane.provider == "kaggle" and track.kernel_ref:
                                k_acc = await db.get(KaggleAccountModel, track.lane.account_id)
                                if k_acc:
                                    await cancel_kaggle_kernel(k_acc, track.kernel_ref)
                            finished_job_ids.append(job_id)
                            requeue_chapter_ids.extend(unfinished_ids)
                            continue
                        continue

                    # Lane finished (completed or failed)
                    finished_job_ids.append(job_id)

                    # Always unassign Colab VM immediately when lane finishes
                    if track.lane.provider == "colab" and track.colab_endpoint:
                        colab_acc = await db.get(ColabAccountModel, track.lane.account_id)
                        if colab_acc:
                            await ColabWorkerService.unassign_runtime(
                                colab_acc, track.colab_endpoint
                            )

                    unfinished = [r[0] for r in ch_rows if r[1] != "complete"]
                    quota_hit = any(
                        is_quota_exhaustion_error(r[2]) for r in ch_rows if r[1] == "failed"
                    )

                    if unfinished and quota_hit:
                        logger.warning(
                            "Quota exhausted on %s account '%s'; reassigning %d unfinished chapter(s).",
                            track.lane.provider,
                            track.lane.label,
                            len(unfinished),
                        )
                        state.exhausted_account_keys.add(
                            (track.lane.provider, track.lane.account_id)
                        )
                        await _mark_account_exhausted(
                            db, track.lane.provider, track.lane.account_id
                        )
                        requeue_chapter_ids.extend(unfinished)

                for old_jid, new_track in repushed_lanes:
                    state.active_lanes.pop(old_jid, None)
                    state.active_lanes[new_track.job_id] = new_track

                for jid in finished_job_ids:
                    track = state.active_lanes.pop(jid, None)
                    if track:
                        await _release_account_if_idle(
                            db, state, track.lane.provider, track.lane.account_id
                        )

                # Prepend any failover chapters ahead of pending overflow chapters
                if requeue_chapter_ids:
                    state.overflow_chapter_ids = requeue_chapter_ids + state.overflow_chapter_ids

                # Dispatch pending chapters (failover or next wave) onto free lanes (max 10/lane)
                while state.overflow_chapter_ids and not state.cancelled:
                    from app.core.disk_guard import get_disk_status

                    _disk_chk = get_disk_status()
                    if _disk_chk.is_critical:
                        logger.critical(
                            "[DiskGuard] Halting wave dispatch for project %s: %s",
                            state.project_id,
                            _disk_chk.warning_message,
                        )
                        state.error_message = _disk_chk.warning_message
                        state.cancelled = True
                        break

                    next_lane = await _select_next_available_lane(state, db)
                    if not next_lane:
                        # No accounts have quota left -> if nothing is still running, report full exhaustion
                        if not state.active_lanes:
                            await handle_complete_quota_exhaustion(
                                state, list(state.overflow_chapter_ids), db
                            )
                            state.overflow_chapter_ids.clear()
                            return
                        # Wait for currently running lanes to finish or free a slot
                        break

                    lane_cap = (
                        MAX_CHAPTERS_PER_KAGGLE_LANE
                        if next_lane.provider == "kaggle"
                        else MAX_CHAPTERS_PER_LANE
                    )
                    batch_ids = state.overflow_chapter_ids[:lane_cap]
                    state.overflow_chapter_ids = state.overflow_chapter_ids[lane_cap:]

                    project = await db.get(ProjectModel, state.project_id)
                    user_obj = (
                        await db.get(UserModel, state.user_id) if state.user_id else None
                    ) or UserModel(
                        id=state.user_id or "system", email="", password_hash="", handle=""
                    )

                    chapters = list(
                        (
                            await db.execute(
                                select(ChapterModel)
                                .where(ChapterModel.id.in_(batch_ids))
                                .options(selectinload(ChapterModel.segments))
                                .order_by(ChapterModel.chapter_number.asc())
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if not chapters or not project:
                        continue

                    new_job_id = str(uuid.uuid4())
                    for ch in chapters:
                        ch.status = "in_production"
                        ch.audio_job_status = "generating"
                        ch.audio_job_error = None
                        ch.audio_account_used = next_lane.label
                        ch.audio_job_id = new_job_id
                        for s in ch.segments:
                            if s.audio_status != "complete":
                                s.audio_status = "queued"
                    if next_lane.provider == "kaggle":
                        next_lane.account_obj.status = "in_use"
                        next_lane.account_obj.last_used_at = datetime.now(UTC)
                    else:
                        next_lane.account_obj.status = "in_use"
                        next_lane.account_obj.last_used_at = datetime.now(UTC)
                    await db.commit()

                    try:
                        disp = await dispatch_single_lane(
                            lane=next_lane,
                            chapters=chapters,
                            project=project,
                            user=user_obj,
                            allow_dev_offline=state.allow_dev_offline,
                            preferred_tts_model=state.preferred_tts_model,
                            cache_to_dataset=state.cache_to_dataset,
                            job_id=new_job_id,
                        )
                        actual_jid = disp["job_id"]
                        state.active_lanes[actual_jid] = ActiveLaneTrack(
                            job_id=actual_jid,
                            lane=next_lane,
                            chapter_ids=[c.id for c in chapters],
                            colab_endpoint=disp.get("colab_endpoint"),
                            kernel_ref=disp.get("kernel_ref"),
                        )
                    except Exception as exc:
                        if is_quota_exhaustion_error(exc):
                            state.exhausted_account_keys.add(
                                (next_lane.provider, next_lane.account_id)
                            )
                            await _mark_account_exhausted(
                                db, next_lane.provider, next_lane.account_id
                            )
                            for ch in chapters:
                                ch.audio_job_status = "queued"
                                ch.audio_job_error = None
                                ch.audio_job_id = None
                                ch.audio_account_used = None
                            await db.commit()
                            # Put these chapters back at the front and immediately try the next account
                            state.overflow_chapter_ids = batch_ids + state.overflow_chapter_ids
                            continue
                        if "concurrent runtime limit" in str(exc).lower():
                            state.single_slot_account_keys.add(
                                (next_lane.provider, next_lane.account_id)
                            )
                            logger.info(
                                "Account %s '%s' enforced 1 concurrent runtime; capping to 1 slot for this batch.",
                                next_lane.provider,
                                next_lane.label,
                            )
                            for ch in chapters:
                                ch.audio_job_status = "queued"
                                ch.audio_job_error = None
                                ch.audio_job_id = None
                                ch.audio_account_used = None
                            await db.commit()
                            await _release_account_if_idle(
                                db, state, next_lane.provider, next_lane.account_id
                            )
                            state.overflow_chapter_ids = batch_ids + state.overflow_chapter_ids
                            continue
                        logger.error(
                            "Transient dispatch error on %s '%s': %s — requeuing %d chapter(s) for retry on next poll.",
                            next_lane.provider,
                            next_lane.label,
                            exc,
                            len(chapters),
                        )
                        for ch in chapters:
                            ch.audio_job_status = "queued"
                            ch.audio_job_error = None
                            ch.audio_job_id = None
                            ch.audio_account_used = None
                        await db.commit()
                        await _release_account_if_idle(
                            db, state, next_lane.provider, next_lane.account_id
                        )
                        state.overflow_chapter_ids = batch_ids + state.overflow_chapter_ids
                        break

                # Mandatory gap-audit pass: before the coordinator can exit as "complete",
                # verify EVERY target chapter is actually `complete` in Postgres and auto-requeue any gaps.
                if (
                    not state.active_lanes
                    and not state.overflow_chapter_ids
                    and not state.cancelled
                    and not state.quota_exhausted
                    and state.all_target_chapter_ids
                    and gap_audit_passes < 3
                ):
                    missing_rows = list(
                        (
                            await db.execute(
                                select(ChapterModel)
                                .where(
                                    ChapterModel.id.in_(state.all_target_chapter_ids),
                                    ChapterModel.audio_job_status != "complete",
                                )
                                .order_by(ChapterModel.chapter_number.asc())
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if missing_rows:
                        gap_audit_passes += 1
                        missing_ids = [c.id for c in missing_rows]
                        missing_nums = [c.chapter_number for c in missing_rows]
                        logger.warning(
                            "Gap audit (pass %d/3) detected %d missing chapter(s) %s — auto-requeuing for synthesis.",
                            gap_audit_passes,
                            len(missing_ids),
                            missing_nums[:20],
                        )
                        for ch in missing_rows:
                            ch.audio_job_status = "queued"
                            ch.audio_job_error = None
                        await db.commit()
                        state.overflow_chapter_ids = missing_ids
    except asyncio.CancelledError:
        state.cancelled = True
        raise
    finally:
        # Ensure any lingering Colab VMs are unassigned if cancelled
        if state.cancelled and state.active_lanes:
            try:
                async with factory() as db:
                    for track in state.active_lanes.values():
                        if track.lane.provider == "colab" and track.colab_endpoint:
                            colab_acc = await db.get(ColabAccountModel, track.lane.account_id)
                            if colab_acc:
                                await ColabWorkerService.unassign_runtime(
                                    colab_acc, track.colab_endpoint
                                )
                        elif track.lane.provider == "kaggle" and track.kernel_ref:
                            k_acc = await db.get(KaggleAccountModel, track.lane.account_id)
                            if k_acc:
                                await cancel_kaggle_kernel(k_acc, track.kernel_ref)
            except Exception as exc:
                logger.warning("Cleanup unassign error during cancel: %s", exc)
        ACTIVE_BATCH_COORDINATORS.pop(state.project_id, None)


def start_batch_coordinator(state: BatchCoordinatorState) -> asyncio.Task:
    """Register and launch the background batch coordinator for a project."""
    prev = ACTIVE_BATCH_COORDINATORS.pop(state.project_id, None)
    if prev and not prev.done():
        prev.cancel()
    BATCH_COORDINATOR_STATES[state.project_id] = state
    task = asyncio.create_task(run_batch_coordinator(state))
    ACTIVE_BATCH_COORDINATORS[state.project_id] = task
    return task


async def stop_batch_coordinator(project_id: str) -> None:
    """Cancel any running batch coordinator for a project and unassign active Colab VMs."""
    state = BATCH_COORDINATOR_STATES.get(project_id)
    if state:
        state.cancelled = True
        state.overflow_chapter_ids.clear()
    task = ACTIVE_BATCH_COORDINATORS.pop(project_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
