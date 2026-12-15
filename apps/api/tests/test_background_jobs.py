import io
import time

from app.core.config import settings
from fastapi.testclient import TestClient


def _auth_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        f"{settings.API_V1_STR}/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def test_async_raw_export_job_lifecycle_and_download(client: TestClient):
    headers = _auth_headers(client)

    # 1. Create & parse a project
    manuscript = (
        'Chapter 1: Dawn\n\nThe sun rose over the quiet hills.\n\n"Good morning," said Alice.\n'
    )
    up = client.post(
        f"{settings.API_V1_STR}/attachments/upload",
        headers=headers,
        files={"file": ("dawn.txt", io.BytesIO(manuscript.encode("utf-8")), "text/plain")},
    )
    assert up.status_code == 200
    att_id = up.json()["data"]["id"]

    proj = client.post(
        f"{settings.API_V1_STR}/projects",
        headers=headers,
        json={"title": "Async Export Novel", "manuscript_attachment_id": att_id},
    )
    assert proj.status_code == 201
    project_id = proj.json()["data"]["id"]

    parse_resp = client.post(
        f"{settings.API_V1_STR}/projects/{project_id}/parse",
        headers=headers,
        json={"strategy": "auto"},
    )
    assert parse_resp.status_code == 200

    # 2. Enqueue raw export asynchronously -> 202 Accepted
    export_resp = client.get(
        f"{settings.API_V1_STR}/projects/{project_id}/export?background=true",
        headers=headers,
    )
    assert export_resp.status_code == 202
    job = export_resp.json()["data"]
    job_id = job["id"]
    assert job["job_type"] == "project_export_raw"
    assert job["status"] in ("queued", "running", "completed")

    # 3. Poll unified /jobs until completed
    deadline = time.monotonic() + 10.0
    final_job = None
    while time.monotonic() < deadline:
        feed = client.get(f"{settings.API_V1_STR}/jobs", headers=headers)
        assert feed.status_code == 200
        items = feed.json()["data"]["items"]
        match = next((it for it in items if it["id"] == job_id), None)
        if match and match["status"] == "completed":
            final_job = match
            break
        time.sleep(0.05)

    assert final_job is not None, "Async export job did not complete in time"
    assert final_job["download_url"] == f"/jobs/{job_id}/download"

    # 4. Download generated ZIP artifact
    dl = client.get(f"{settings.API_V1_STR}/jobs/{job_id}/download", headers=headers)
    assert dl.status_code == 200
    assert "application/zip" in dl.headers.get("content-type", "")
    assert len(dl.content) > 100

    # 5. Dismiss finished job
    dismiss = client.delete(f"{settings.API_V1_STR}/jobs/{job_id}", headers=headers)
    assert dismiss.status_code == 200


def test_fcm_token_registration_and_status(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "FCM_ENABLED", False)
    headers = _auth_headers(client)

    status_resp = client.get(f"{settings.API_V1_STR}/notifications/fcm/status", headers=headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["data"]["fcm_configured"] is False

    token = "test_fcm_device_token_1234567890_abcdef"
    reg = client.post(
        f"{settings.API_V1_STR}/notifications/fcm/tokens",
        headers=headers,
        json={"token": token, "device_label": "MacBook Chrome"},
    )
    assert reg.status_code == 200
    assert reg.json()["data"]["registered"] is True

    status_after = client.get(f"{settings.API_V1_STR}/notifications/fcm/status", headers=headers)
    assert status_after.json()["data"]["registered_devices"] >= 1

    # Test notification gracefully no-ops when FCM_ENABLED=false
    test_push = client.post(f"{settings.API_V1_STR}/notifications/fcm/test", headers=headers)
    assert test_push.status_code == 200
    assert test_push.json()["data"]["fcm_configured"] is False

    unreg = client.request(
        "DELETE",
        f"{settings.API_V1_STR}/notifications/fcm/tokens",
        headers=headers,
        json={"token": token},
    )
    assert unreg.status_code == 200
    assert unreg.json()["data"]["removed"] is True


def test_unified_jobs_feed_handles_continuity_and_packaging_models(client: TestClient):
    import sqlite3
    import uuid
    from datetime import UTC, datetime

    from tests.conftest import TEST_DB_PATH

    headers = _auth_headers(client)
    proj = client.post(
        f"{settings.API_V1_STR}/projects",
        headers=headers,
        json={"title": "Unified Feed Regression Novel"},
    )
    assert proj.status_code == 201
    project_id = proj.json()["data"]["id"]

    me = client.get(f"{settings.API_V1_STR}/auth/me", headers=headers).json()["data"]
    user_id = me["id"]
    now = datetime.now(UTC).isoformat()

    cont_id = str(uuid.uuid4())
    pkg_id = str(uuid.uuid4())
    with sqlite3.connect(TEST_DB_PATH) as conn:
        conn.execute(
            "INSERT INTO continuity_audit_runs "
            "(id, project_id, user_id, mode, status, progress_percent, stage, stage_label, "
            "chapters_scanned, segments_scanned, issues_found, errors_count, warnings_count, "
            "info_count, created_at, updated_at) "
            "VALUES (?, ?, ?, 'deterministic', 'completed', 100, 'done', 'Audit finished', "
            "10, 100, 2, 1, 1, 0, ?, ?)",
            (cont_id, project_id, user_id, now, now),
        )
        conn.execute(
            "INSERT INTO packaging_jobs "
            "(id, project_id, user_id, status, format, mode, split_strategy, aac_bitrate, "
            "total_volumes, completed_volumes, progress_percentage, current_step, created_at, updated_at) "
            "VALUES (?, ?, ?, 'completed', 'm4b', 'all_synthesized', 'single', '96k', "
            "1, 1, 100, 'Packaged 1 volume', ?, ?)",
            (pkg_id, project_id, user_id, now, now),
        )
        conn.commit()

    feed = client.get(f"{settings.API_V1_STR}/jobs?limit=50", headers=headers)
    assert feed.status_code == 200
    items = feed.json()["data"]["items"]
    by_id = {it["id"]: it for it in items}
    assert cont_id in by_id
    assert by_id[cont_id]["current_step"] == "Audit finished"
    assert pkg_id in by_id
    assert by_id[pkg_id]["progress_percent"] == 100.0
