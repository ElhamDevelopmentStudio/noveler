from collections import namedtuple
from unittest.mock import AsyncMock, patch

import pytest
from app.core.disk_guard import (
    check_and_enforce_disk_guard,
    enforce_disk_space_available,
    get_disk_status,
)
from app.services.kaggle_worker import build_kaggle_worker_script
from novelova_core.exceptions import AppError

_Usage = namedtuple("usage", ["total", "used", "free"])


def test_disk_status_normal_and_critical():
    with patch("app.core.disk_guard.shutil.disk_usage", return_value=_Usage(100, 75, 25)):
        st = get_disk_status(threshold_percent=90.0)
        assert st.used_percent == 75.0
        assert st.is_critical is False
        assert st.warning_message is None
        assert enforce_disk_space_available("test", threshold_percent=90.0).is_critical is False

    with patch("app.core.disk_guard.shutil.disk_usage", return_value=_Usage(100, 92, 8)):
        st = get_disk_status(threshold_percent=90.0)
        assert st.used_percent == 92.0
        assert st.is_critical is True
        assert st.warning_message is not None
        with pytest.raises(AppError) as exc_info:
            enforce_disk_space_available("batch audio synthesis", threshold_percent=90.0)
        assert exc_info.value.code == "DISK_SPACE_CRITICAL"
        assert exc_info.value.status_code == 507


def test_health_endpoint_includes_disk_guard(client):
    with patch("app.core.disk_guard.shutil.disk_usage", return_value=_Usage(1000, 910, 90)):
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["diskWarning"] is True
        assert body["disk"]["usedPercent"] == 91.0
        assert body["disk"]["isCritical"] is True
        assert body["diskWarningMessage"]


@pytest.mark.asyncio
async def test_disk_guard_watchdog_auto_cancels_active_projects():
    from app.services.compute_pool import ACTIVE_BATCH_COORDINATORS

    fake_pid = "proj-disk-critical-test"
    ACTIVE_BATCH_COORDINATORS[fake_pid] = AsyncMock()
    try:
        with (
            patch("app.core.disk_guard.shutil.disk_usage", return_value=_Usage(100, 95, 5)),
            patch(
                "app.services.chapter.ChapterService.cancel_batch_audio",
                new_callable=AsyncMock,
            ) as mock_cancel,
            patch(
                "app.core.disk_guard._send_disk_telegram_alert",
                new_callable=AsyncMock,
            ) as mock_tg,
        ):
            res = await check_and_enforce_disk_guard()
            assert res["is_critical"] is True
            assert res["stopped_projects"] >= 1
            called_pids = [call.args[0] for call in mock_cancel.await_args_list]
            assert fake_pid in called_pids
            mock_tg.assert_awaited_once()
    finally:
        ACTIVE_BATCH_COORDINATORS.pop(fake_pid, None)


def test_qwen3_worker_refuses_silent_sine_wave_fallback():
    script = build_kaggle_worker_script(
        job_id="job-no-hum",
        project_id="proj-no-hum",
        tts_model="qwen3-tts",
        r2_endpoint="https://r2.example.com",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
    )
    compile(script, "<kaggle_worker_no_hum>", "exec")
    assert "Aborting chapter to prevent corrupted output." in script
