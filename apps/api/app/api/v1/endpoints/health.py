import time
from datetime import UTC, datetime

from app.core.config import settings
from app.core.disk_guard import get_disk_status
from fastapi import APIRouter

router = APIRouter()
START_TIME = time.time()


@router.get("/health")
def health_check():
    """Return health check and runtime status information (including VPS disk guardrail)."""
    uptime = round(time.time() - START_TIME, 2)
    disk = get_disk_status()
    return {
        "status": "ok",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "uptimeSeconds": uptime,
        "timestamp": datetime.now(UTC).isoformat(),
        "disk": disk.to_dict(),
        "diskWarning": disk.is_critical,
        "diskWarningMessage": disk.warning_message,
    }
