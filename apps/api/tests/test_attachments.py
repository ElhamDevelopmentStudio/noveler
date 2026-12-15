import io

from app.core.config import settings
from fastapi.testclient import TestClient


def test_attachment_upload_claim_flow(client: TestClient):
    # 1. Login to get token
    login_resp = client.post(
        f"{settings.API_V1_STR}/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 2. Upload an image attachment
    fake_image_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    files = {
        "file": ("test_avatar.png", io.BytesIO(fake_image_bytes), "image/png"),
    }
    upload_resp = client.post(
        f"{settings.API_V1_STR}/attachments/upload",
        headers=headers,
        files=files,
    )
    assert upload_resp.status_code == 200
    upload_data = upload_resp.json()
    assert upload_data["success"] is True
    attachment = upload_data["data"]
    attachment_id = attachment["id"]
    assert attachment["filename"] == "test_avatar.png"
    assert attachment["content_type"] == "image/png"
    assert attachment["claimed_at"] is None
    assert "url" in attachment
    assert attachment["url"] is not None

    # 3. Verify getting attachment by ID directly
    get_resp = client.get(
        f"{settings.API_V1_STR}/attachments/{attachment_id}",
        headers=headers,
    )
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["id"] == attachment_id
    assert get_resp.json()["data"]["claimed_at"] is None

    # 4. Claim the attachment by associating with user profile
    update_resp = client.put(
        f"{settings.API_V1_STR}/auth/me",
        headers=headers,
        json={
            "avatar_attachment_id": attachment_id,
        },
    )
    assert update_resp.status_code == 200
    updated_user = update_resp.json()["data"]
    assert updated_user["avatar_attachment_id"] == attachment_id
    assert updated_user["avatar_url"] is not None

    # 5. Verify the attachment's claimed_at is now populated
    claimed_get_resp = client.get(
        f"{settings.API_V1_STR}/attachments/{attachment_id}",
        headers=headers,
    )
    assert claimed_get_resp.status_code == 200
    assert claimed_get_resp.json()["data"]["claimed_at"] is not None

    # 6. Verify GET /me returns the avatar_attachment_id and presigned avatar_url
    me_resp = client.get(f"{settings.API_V1_STR}/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["avatar_attachment_id"] == attachment_id
    assert me_resp.json()["data"]["avatar_url"] is not None

    # 7. Reset avatar back to None for clean teardown
    client.put(
        f"{settings.API_V1_STR}/auth/me",
        headers=headers,
        json={
            "avatar_attachment_id": "",
        },
    )


def _login_headers(client: TestClient) -> dict[str, str]:
    login_resp = client.post(
        f"{settings.API_V1_STR}/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_chunked_attachment_upload_flow(client: TestClient):
    headers = _login_headers(client)
    part_a = b"Chapter 1: The Beginning\n" * 400
    part_b = b"Chapter 2: The Journey\n" * 400
    part_c = b"Chapter 3: The End\n" * 200
    full_payload = part_a + part_b + part_c

    # 1. Initialize chunked upload session
    init_resp = client.post(
        f"{settings.API_V1_STR}/attachments/uploads/init",
        headers=headers,
        json={
            "filename": "large_novel.txt",
            "content_type": "text/plain",
            "total_size": len(full_payload),
            "total_chunks": 3,
        },
    )
    assert init_resp.status_code == 200
    upload_id = init_resp.json()["data"]["upload_id"]
    assert init_resp.json()["data"]["chunk_size"] > 0

    # 2. Upload chunks (including an idempotent retry of chunk 1)
    for idx, chunk in enumerate([part_a, part_b, part_b, part_c]):
        chunk_index = 1 if idx == 2 else (idx if idx < 2 else 2)
        chunk_resp = client.post(
            f"{settings.API_V1_STR}/attachments/uploads/{upload_id}/chunks/{chunk_index}",
            headers=headers,
            files={
                "file": (
                    f"large_novel.txt.part{chunk_index}",
                    io.BytesIO(chunk),
                    "application/octet-stream",
                )
            },
        )
        assert chunk_resp.status_code == 200
        assert chunk_resp.json()["data"]["received_bytes"] == len(chunk)

    # 3. Complete chunked upload
    complete_resp = client.post(
        f"{settings.API_V1_STR}/attachments/uploads/{upload_id}/complete",
        headers=headers,
    )
    assert complete_resp.status_code == 200
    attachment = complete_resp.json()["data"]
    assert attachment["filename"] == "large_novel.txt"
    assert attachment["content_type"] == "text/plain"
    assert attachment["size"] == len(full_payload)

    # 4. Verify assembled content matches byte-for-byte
    content_resp = client.get(
        f"{settings.API_V1_STR}/attachments/{attachment['id']}/content",
        headers=headers,
    )
    assert content_resp.status_code == 200
    assert content_resp.content == full_payload


def test_chunked_upload_missing_chunk_and_abort(client: TestClient):
    headers = _login_headers(client)

    init_resp = client.post(
        f"{settings.API_V1_STR}/attachments/uploads/init",
        headers=headers,
        json={
            "filename": "incomplete.txt",
            "content_type": "text/plain",
            "total_size": 20,
            "total_chunks": 2,
        },
    )
    assert init_resp.status_code == 200
    upload_id = init_resp.json()["data"]["upload_id"]

    # Upload only chunk 0
    chunk_resp = client.post(
        f"{settings.API_V1_STR}/attachments/uploads/{upload_id}/chunks/0",
        headers=headers,
        files={"file": ("part0", io.BytesIO(b"0123456789"), "application/octet-stream")},
    )
    assert chunk_resp.status_code == 200

    # Completing with missing chunk 1 should fail cleanly with 400
    complete_resp = client.post(
        f"{settings.API_V1_STR}/attachments/uploads/{upload_id}/complete",
        headers=headers,
    )
    assert complete_resp.status_code == 400

    # Abort should succeed and remove session
    abort_resp = client.delete(
        f"{settings.API_V1_STR}/attachments/uploads/{upload_id}",
        headers=headers,
    )
    assert abort_resp.status_code == 200
    assert abort_resp.json()["data"]["aborted"] is True

    # Subsequent complete should return 404
    after_abort = client.post(
        f"{settings.API_V1_STR}/attachments/uploads/{upload_id}/complete",
        headers=headers,
    )
    assert after_abort.status_code == 404
