import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.core.security import encrypt_secret
from app.models.colab_account import ColabAccountModel
from app.services.colab_account import (
    mask_colab_credentials,
    parse_colab_credentials,
    strip_colab_xssi_prefix,
)
from app.services.colab_worker import ColabWorkerService
from novelova_core.exceptions import ValidationError

SAMPLE_CREDS = {
    "refresh_token": "1//0g_test_refresh_token_1234567890",
    "client_id": "1234567890-test.apps.googleusercontent.com",
    "client_secret": "GOCSPX-test-secret",
    "token_uri": "https://oauth2.googleapis.com/token",
}


def _auth_headers(client) -> dict[str, str]:
    from app.core.security import create_access_token
    from app.db import session as db_session
    from app.models.user import UserModel
    from sqlalchemy import select
    import asyncio

    async def _get_admin_id() -> str:
        async with db_session.get_session_factory()() as db:
            user = (await db.execute(select(UserModel).limit(1))).scalar_one()
            return user.id

    user_id = asyncio.run(_get_admin_id())
    token = create_access_token(subject=user_id)
    return {"Authorization": f"Bearer {token}"}


def test_strip_xssi_and_parse_and_mask():
    assert strip_colab_xssi_prefix(")]}'\n{\"currentBalance\": 181.5}") == '{"currentBalance": 181.5}'
    assert strip_colab_xssi_prefix('{"ok": true}') == '{"ok": true}'

    parsed = parse_colab_credentials(json.dumps(SAMPLE_CREDS))
    assert parsed["refresh_token"] == SAMPLE_CREDS["refresh_token"]
    assert parsed["token_uri"] == "https://oauth2.googleapis.com/token"

    masked = mask_colab_credentials(json.dumps(SAMPLE_CREDS))
    assert "7890" in masked
    assert SAMPLE_CREDS["refresh_token"] not in masked

    with pytest.raises(ValidationError):
        parse_colab_credentials('{"refresh_token": "only_one_field"}')


def test_colab_accounts_crud_and_summary(client):
    headers = _auth_headers(client)
    mock_verify = AsyncMock(
        return_value={
            "success": True,
            "label": "primary-pro",
            "compute_units_balance": 181.25,
            "usage_rate": 0.0,
            "active_assignments": 0,
            "message": "Connected! Balance: 181.25 compute units (active: 0)",
        }
    )

    with (
        patch("app.services.colab_account.verify_colab_credentials", mock_verify),
        patch("app.api.v1.endpoints.colab.verify_colab_credentials", mock_verify),
    ):
        # 1. Direct test-credentials
        test_res = client.post(
            "/api/v1/profile/colab/test-credentials",
            headers=headers,
            json={"label": "primary-pro", "credentials_json": json.dumps(SAMPLE_CREDS)},
        )
        assert test_res.status_code == 200
        assert test_res.json()["data"]["compute_units_balance"] == 181.25

        # 2. Create account
        create_res = client.post(
            "/api/v1/profile/colab/accounts",
            headers=headers,
            json={
                "label": "primary-pro",
                "credentials_json": json.dumps(SAMPLE_CREDS),
                "default_gpu": "L4",
                "priority": 1,
                "is_active": True,
                "verify_first": True,
            },
        )
        assert create_res.status_code in (200, 201)
        created = create_res.json()["data"]
        acc_id = created["id"]
        assert created["label"] == "primary-pro"
        assert created["default_gpu"] == "L4"
        assert created["compute_units_balance"] == 181.25
        assert SAMPLE_CREDS["refresh_token"] not in created["credentials_masked"]

        # 3. List accounts
        list_res = client.get("/api/v1/profile/colab/accounts", headers=headers)
        assert list_res.status_code == 200
        assert any(a["id"] == acc_id for a in list_res.json()["data"])

        # 4. Pool summary
        sum_res = client.get("/api/v1/profile/colab/summary", headers=headers)
        assert sum_res.status_code == 200
        summary = sum_res.json()["data"]
        assert summary["total_accounts"] >= 1
        assert summary["total_compute_units"] >= 181.25

        # 5. Update account
        upd_res = client.patch(
            f"/api/v1/profile/colab/accounts/{acc_id}",
            headers=headers,
            json={"default_gpu": "A100", "priority": 2},
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["data"]["default_gpu"] == "A100"
        assert upd_res.json()["data"]["priority"] == 2

        # 6. Test saved account
        saved_test = client.post(f"/api/v1/profile/colab/accounts/{acc_id}/test", headers=headers)
        assert saved_test.status_code == 200
        assert saved_test.json()["data"]["success"] is True

        # 7. Delete account
        del_res = client.delete(f"/api/v1/profile/colab/accounts/{acc_id}", headers=headers)
        assert del_res.status_code == 200


@pytest.mark.asyncio
async def test_colab_worker_provision_upload_and_unassign():
    account = ColabAccountModel(
        id="acc-test-1",
        user_id="user-1",
        label="pro-test",
        encrypted_credentials=encrypt_secret(json.dumps(SAMPLE_CREDS)),
        default_gpu="T4",
        priority=1,
        is_active=True,
        status="available",
    )

    get_xsrf_resp = MagicMock(status_code=200, text=")]}'\n{\"token\": \"xsrf-123\"}")
    post_assign_resp = MagicMock(
        status_code=200,
        text=")]}'\n"
        + json.dumps(
            {
                "endpoint": "m-s-abc123",
                "runtimeProxyInfo": {
                    "url": "https://abc123.colab.googleusercontent.com",
                    "token": "proxy-tok-999",
                },
            }
        ),
    )
    put_contents_resp = MagicMock(status_code=201, text="{}")
    post_kernel_resp = MagicMock(status_code=201)
    post_kernel_resp.json.return_value = {"id": "kern-42"}
    post_unassign_resp = MagicMock(status_code=200, text="{}")

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False
    mock_client.get.side_effect = [get_xsrf_resp, get_xsrf_resp]
    mock_client.post.side_effect = [post_assign_resp, post_kernel_resp, post_unassign_resp]
    mock_client.put.return_value = put_contents_resp

    with (
        patch("app.services.colab_worker.refresh_colab_access_token", AsyncMock(return_value="ya29.tok")),
        patch("app.services.colab_worker.httpx.AsyncClient", return_value=mock_client),
        patch.object(
            ColabWorkerService,
            "_execute_code_on_kernel",
            AsyncMock(return_value="LAUNCHED_PID=999\n"),
        ) as mock_exec,
    ):
        runtime = await ColabWorkerService.provision_gpu_runtime(account)
        assert runtime["endpoint"] == "m-s-abc123"
        assert runtime["accelerator"] == "T4"

        launch = await ColabWorkerService.upload_and_launch_script(
            runtime=runtime,
            script_source="print('hello colab')\n",
            remote_filename="test_job.py",
        )
        assert launch["kernel_id"] == "kern-42"
        assert "LAUNCHED_PID=999" in launch["launch_output"]
        mock_exec.assert_awaited_once()

        ok = await ColabWorkerService.unassign_runtime(account, runtime["endpoint"])
        assert ok is True
