"""VPS Disk Space Guardrail.

Monitors host disk utilization and automatically halts all active synthesis
and blocks new heavy actions whenever disk usage reaches or exceeds the
configured threshold (default: 90%).
"""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from novelova_core.exceptions import AppError
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.disk_guard")

# Throttle outbound Telegram alerts to at most once every 15 minutes
_LAST_ALERT_TS: float = 0.0
_ALERT_COOLDOWN_SECONDS: float = 900.0


@dataclass(frozen=True)
class DiskStatus:
    path: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_percent: float
    threshold_percent: float
    is_critical: bool
    warning_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "totalBytes": self.total_bytes,
            "usedBytes": self.used_bytes,
            "freeBytes": self.free_bytes,
            "usedPercent": self.used_percent,
            "thresholdPercent": self.threshold_percent,
            "isCritical": self.is_critical,
            "warningMessage": self.warning_message,
        }


def get_disk_status(
    path: str | None = None,
    threshold_percent: float | None = None,
) -> DiskStatus:
    """Measure host disk usage for the configured mount path."""
    target_path = path or settings.DISK_MONITOR_PATH or "/"
    threshold = float(
        threshold_percent
        if threshold_percent is not None
        else settings.DISK_ALERT_THRESHOLD_PERCENT
    )
    usage = shutil.disk_usage(target_path)
    total = max(1, int(usage.total))
    used = int(usage.used)
    free = int(usage.free)
    used_pct = round((used / float(total)) * 100.0, 1)
    is_critical = used_pct >= threshold
    warning_msg: str | None = None
    if is_critical:
        free_gb = free / float(1024**3)
        total_gb = total / float(1024**3)
        warning_msg = (
            f"VPS disk space critical ({used_pct:.1f}% used, {free_gb:.1f} GiB free of "
            f"{total_gb:.1f} GiB; threshold {threshold:.0f}%). All synthesis and heavy "
            f"storage actions are halted until disk space is freed."
        )
    return DiskStatus(
        path=target_path,
        total_bytes=total,
        used_bytes=used,
        free_bytes=free,
        used_percent=used_pct,
        threshold_percent=threshold,
        is_critical=is_critical,
        warning_message=warning_msg,
    )


def enforce_disk_space_available(
    action: str = "this action",
    *,
    path: str | None = None,
    threshold_percent: float | None = None,
) -> DiskStatus:
    """Raise HTTP 507 DISK_SPACE_CRITICAL if VPS disk usage >= threshold."""
    status = get_disk_status(path=path, threshold_percent=threshold_percent)
    if status.is_critical:
        raise AppError(
            f"{status.warning_message} Blocked: {action}.",
            code="DISK_SPACE_CRITICAL",
            status_code=507,
        )
    return status


async def _send_disk_telegram_alert(status: DiskStatus, stopped_projects: int) -> None:
    """Best-effort throttled Telegram alert to configured admin/user bots."""
    global _LAST_ALERT_TS
    now = time.monotonic()
    if (now - _LAST_ALERT_TS) < _ALERT_COOLDOWN_SECONDS:
        return
    _LAST_ALERT_TS = now

    try:
        from app.core.security import decrypt_secret
        from app.db.session import get_session_factory
        from app.models.user import UserModel
        from app.services.telegram import TelegramService
        from sqlalchemy import select

        factory = get_session_factory()
        async with factory() as db:
            users = list((await db.execute(select(UserModel))).scalars().all())
            for u in users:
                prefs = u.preferences or {}
                tg = prefs.get("telegram") if isinstance(prefs, dict) else None
                if not isinstance(tg, dict) or not tg.get("enabled"):
                    continue
                enc_token = tg.get("encrypted_bot_token")
                chat_id = tg.get("chat_id")
                if not enc_token or not chat_id:
                    continue
                try:
                    bot_token = decrypt_secret(enc_token)
                    text = (
                        f"🚨 <b>Novelova VPS Disk Space Critical ({status.used_percent:.1f}%)</b>\n"
                        f"{status.warning_message}\n"
                        f"Auto-stopped active synthesis on {stopped_projects} project(s)."
                    )
                    await TelegramService.send_message(bot_token, str(chat_id), text)
                except Exception as send_err:
                    logger.warning("Failed sending disk alert via Telegram: %s", send_err)
    except Exception as exc:
        logger.warning("Disk Telegram alert notice: %s", exc)


async def check_and_enforce_disk_guard() -> dict[str, Any]:
    """Periodic watchdog: if disk >= 90%, log critical warning and stop all active synthesis."""
    status = get_disk_status()
    if not status.is_critical:
        return {"is_critical": False, "used_percent": status.used_percent, "stopped_projects": 0}

    logger.critical("[DiskGuard] %s", status.warning_message)
    stopped_project_ids: set[str] = set()

    try:
        from app.db.session import get_session_factory
        from app.models.chapter import ChapterModel
        from app.services.chapter import ChapterService
        from app.services.compute_pool import (
            ACTIVE_BATCH_COORDINATORS,
            BATCH_COORDINATOR_STATES,
        )
        from sqlalchemy import select

        # 1. Collect all projects with in-memory active coordinators or in-flight chapters
        candidate_pids = set(ACTIVE_BATCH_COORDINATORS.keys()) | set(
            BATCH_COORDINATOR_STATES.keys()
        )
        factory = get_session_factory()
        async with factory() as db:
            db_pids = list(
                (
                    await db.execute(
                        select(ChapterModel.project_id)
                        .where(ChapterModel.audio_job_status.in_(("generating", "queued")))
                        .distinct()
                    )
                )
                .scalars()
                .all()
            )
            candidate_pids.update(db_pids)

            for pid in candidate_pids:
                try:
                    state = BATCH_COORDINATOR_STATES.get(pid)
                    if state:
                        state.error_message = status.warning_message
                    await ChapterService.cancel_batch_audio(pid, db)
                    stopped_project_ids.add(pid)
                    logger.critical(
                        "[DiskGuard] Auto-stopped active synthesis for project %s due to %.1f%% disk usage.",
                        pid,
                        status.used_percent,
                    )
                except Exception as cancel_err:
                    logger.error(
                        "[DiskGuard] Failed stopping synthesis for project %s: %s",
                        pid,
                        cancel_err,
                    )
    except Exception as exc:
        logger.error("[DiskGuard] Watchdog enforcement error: %s", exc)

    await _send_disk_telegram_alert(status, len(stopped_project_ids))
    return {
        "is_critical": True,
        "used_percent": status.used_percent,
        "stopped_projects": len(stopped_project_ids),
    }
