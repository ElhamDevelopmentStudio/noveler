import asyncio
import base64
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from app.core.security import decrypt_secret
from app.models.colab_account import ColabAccountModel
from app.services.colab_account import (
    COLAB_DOMAIN,
    parse_colab_credentials,
    refresh_colab_access_token,
    strip_colab_xssi_prefix,
)
from novelova_core.exceptions import ValidationError
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.colab_worker")


def _clean_colab_error_body(raw_text: str) -> str:
    """Extract a readable summary from Google HTML/JSON error pages instead of dumping raw HTML."""
    text = (raw_text or "").strip()
    if not text:
        return "Empty error response"
    if "<html" in text.lower() or "<!doctype" in text.lower():
        m = re.search(r"<title[^>]*>(.*?)</title>", text, flags=re.IGNORECASE | re.DOTALL)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
        stripped = re.sub(r"<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", stripped).strip()[:180]
    return text[:220]


class ColabWorkerService:
    """
    Headless server-side Google Colab GPU dispatcher.
    Provisions a Colab GPU VM directly from the FastAPI server using the user's encrypted
    OAuth2 credentials, uploads & executes a self-contained worker Python script (identical
    R2 manifest + receipt protocol as KaggleWorkerService / VoiceDesignService), and cleanly
    unassigns the VM when done so zero compute units are leaked.
    """

    @staticmethod
    def _colab_headers(access_token: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "X-Colab-Client-Agent": "colab-cli",
        }
        if extra:
            h.update(extra)
        return h

    @classmethod
    async def provision_gpu_runtime(
        cls,
        account: ColabAccountModel,
        gpu_type: str | None = None,
        allow_release_stale: bool = True,
    ) -> dict[str, Any]:
        """Provision a fresh Colab GPU runtime via GET+POST `/tun/m/assign`."""
        raw_json = decrypt_secret(account.encrypted_credentials)
        creds = parse_colab_credentials(raw_json)
        access_token = await refresh_colab_access_token(creds)

        accelerator = (gpu_type or account.default_gpu or "T4").upper()
        nbh = f"{uuid.uuid4().hex[:8]}_{uuid.uuid4().hex[:4]}_{uuid.uuid4().hex[:4]}_{uuid.uuid4().hex[:4]}_{uuid.uuid4().hex[:12]}........"
        assign_url = f"{COLAB_DOMAIN}/tun/m/assign"
        params = {
            "nbh": nbh,
            "variant": "GPU",
            "accelerator": accelerator,
            "authuser": "0",
        }

        assign_data: dict[str, Any] | None = None
        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=60.0) as client:
            for attempt in range(1, 5):
                try:
                    # 1. GET XSRF token
                    get_resp = await client.get(
                        assign_url,
                        params=params,
                        headers=cls._colab_headers(access_token),
                    )
                    if get_resp.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                        logger.warning(
                            "Colab assign GET transient %s for '%s' (attempt %d/4); retrying...",
                            get_resp.status_code,
                            account.label,
                            attempt,
                        )
                        await asyncio.sleep(3.0 * attempt)
                        continue
                    if get_resp.status_code in (401, 403):
                        raise ValidationError(
                            f"Google Colab authentication expired for '{account.label}' (HTTP {get_resp.status_code}). "
                            "Reconnect this account in Profile → Google Colab GPU."
                        )
                    if get_resp.status_code != 200:
                        raise ValidationError(
                            f"Colab assign GET failed ({get_resp.status_code}): {_clean_colab_error_body(get_resp.text)}"
                        )
                    get_data = json.loads(strip_colab_xssi_prefix(get_resp.text))
                    xsrf_token = get_data.get("token")
                    if not xsrf_token:
                        raise ValidationError(
                            "Colab assign response did not include an XSRF token."
                        )

                    # 2. POST to provision runtime
                    post_resp = await client.post(
                        assign_url,
                        params=params,
                        headers=cls._colab_headers(
                            access_token, {"X-Goog-Colab-Token": xsrf_token}
                        ),
                    )
                    if post_resp.status_code == 412 and not allow_release_stale:
                        # Concurrent Colab Pro slot (slot 1+): never tear down existing active runtimes
                        # on this account, and avoid quota keywords so the account stays active on slot 0.
                        raise ValidationError(
                            f"Google Colab account '{account.label}' reached its concurrent runtime limit "
                            f"for {accelerator} (HTTP 412); keeping existing active session running."
                        )
                    if post_resp.status_code == 412 and attempt < 3:
                        # HTTP 412 on Colab /tun/m/assign typically means an existing runtime is still
                        # assigned on this account (free tier allows only 1 GPU runtime). Clean up
                        # stale assignments and retry automatically!
                        logger.warning(
                            "Colab assign POST returned 412 for '%s' (attempt %d); releasing stale assignments and retrying...",
                            account.label,
                            attempt,
                        )
                        released = await cls._release_active_assignments(client, access_token)
                        if released > 0:
                            await asyncio.sleep(2.0)
                            continue
                        raise ValidationError(
                            f"Google Colab account '{account.label}' temporarily could not allocate a {accelerator} GPU "
                            f"(HTTP 412: active runtime slot busy or transient capacity limit). "
                            f"Close open Colab tabs, switch Colab accounts, or retry shortly."
                        )
                    if post_resp.status_code == 412:
                        raise ValidationError(
                            f"Google Colab account '{account.label}' temporarily could not allocate a {accelerator} GPU "
                            f"(HTTP 412: active runtime slot busy or transient capacity limit). "
                            f"Close open Colab tabs, switch Colab accounts, or retry shortly."
                        )
                    if post_resp.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                        logger.warning(
                            "Colab assign POST transient %s for '%s' (attempt %d/4); retrying...",
                            post_resp.status_code,
                            account.label,
                            attempt,
                        )
                        await asyncio.sleep(3.0 * attempt)
                        continue
                    if post_resp.status_code in (401, 403):
                        raise ValidationError(
                            f"Google Colab authentication expired for '{account.label}' (HTTP {post_resp.status_code}). "
                            "Reconnect this account in Profile → Google Colab GPU."
                        )
                    if post_resp.status_code != 200:
                        raise ValidationError(
                            f"Colab assign POST failed ({post_resp.status_code}): {_clean_colab_error_body(post_resp.text)}"
                        )
                    assign_data = json.loads(strip_colab_xssi_prefix(post_resp.text))
                    break
                except httpx.RequestError as req_exc:
                    last_err = req_exc
                    if attempt < 4:
                        logger.warning(
                            "Colab assign network error for '%s' (attempt %d/4): %s; retrying...",
                            account.label,
                            attempt,
                            req_exc,
                        )
                        await asyncio.sleep(3.0 * attempt)
                        continue
                    raise ValidationError(f"Colab assign network error: {req_exc}") from req_exc

        if not assign_data:
            raise ValidationError(f"Colab assign failed after retries: {last_err}")

        endpoint = assign_data.get("endpoint")
        proxy_info = assign_data.get("runtimeProxyInfo") or {}
        proxy_url = proxy_info.get("url")
        proxy_token = proxy_info.get("token")
        if not endpoint or not proxy_url or not proxy_token:
            raise ValidationError(
                f"Incomplete Colab runtime assignment payload: {list(assign_data.keys())}"
            )

        logger.info(
            "Provisioned Colab %s runtime '%s' for account '%s'",
            accelerator,
            endpoint,
            account.label,
        )
        return {
            "endpoint": endpoint,
            "proxy_url": proxy_url.rstrip("/"),
            "proxy_token": proxy_token,
            "accelerator": accelerator,
            "access_token": access_token,
        }

    @classmethod
    async def upload_and_launch_script(
        cls,
        runtime: dict[str, Any],
        script_source: str,
        remote_filename: str = "novelova_worker_job.py",
    ) -> dict[str, Any]:
        """Upload Python script to Colab VM via Jupyter Contents API and launch it detached."""
        proxy_url = runtime["proxy_url"]
        proxy_headers = {
            "X-Colab-Runtime-Proxy-Token": runtime["proxy_token"],
            "X-Colab-Client-Agent": "colab-cli",
            "Content-Type": "application/json",
        }
        b64_content = base64.b64encode(script_source.encode("utf-8")).decode("ascii")

        async with httpx.AsyncClient(timeout=45.0) as client:
            # 1. Upload script via Jupyter Contents API
            put_resp = await client.put(
                f"{proxy_url}/api/contents/{remote_filename}",
                headers=proxy_headers,
                json={
                    "type": "file",
                    "format": "base64",
                    "content": b64_content,
                },
            )
            if put_resp.status_code not in (200, 201):
                raise ValidationError(
                    f"Failed to upload worker script to Colab VM ({put_resp.status_code}): {put_resp.text[:200]}"
                )

            # 2. Ensure a Jupyter kernel exists
            kern_resp = await client.post(
                f"{proxy_url}/api/kernels",
                headers=proxy_headers,
                json={"name": "python3"},
            )
            if kern_resp.status_code not in (200, 201):
                raise ValidationError(
                    f"Failed to start Jupyter kernel on Colab VM ({kern_resp.status_code}): {kern_resp.text[:200]}"
                )
            kernel_id = kern_resp.json().get("id")
            if not kernel_id:
                raise ValidationError("Colab Jupyter kernel response did not include a kernel id.")

        # 3. Execute a detached launcher on the kernel via Jupyter WebSocket channels
        log_filename = f"{remote_filename}.log"
        launch_code = (
            "import os, subprocess, sys\n"
            f"script_path = '/content/{remote_filename}'\n"
            f"log_path = '/content/{log_filename}'\n"
            "if not os.path.exists(script_path):\n"
            "    script_path = os.path.abspath(os.path.basename(script_path))\n"
            "log_f = open(log_path, 'wb')\n"
            "proc = subprocess.Popen(\n"
            "    [sys.executable, '-u', script_path],\n"
            "    stdout=log_f,\n"
            "    stderr=subprocess.STDOUT,\n"
            "    start_new_session=True,\n"
            ")\n"
            "print(f'LAUNCHED_PID={proc.pid}')\n"
        )
        launched_output = await cls._execute_code_on_kernel(
            proxy_url=proxy_url,
            proxy_token=runtime["proxy_token"],
            kernel_id=kernel_id,
            code=launch_code,
        )

        logger.info(
            "Uploaded & launched '%s' (%d bytes) on Colab runtime '%s' (kernel=%s, out=%s)",
            remote_filename,
            len(script_source),
            runtime["endpoint"],
            kernel_id,
            launched_output.strip()[:120],
        )
        return {
            "endpoint": runtime["endpoint"],
            "remote_filename": remote_filename,
            "kernel_id": kernel_id,
            "launch_output": launched_output.strip(),
        }

    @classmethod
    async def _execute_code_on_kernel(
        cls,
        proxy_url: str,
        proxy_token: str,
        kernel_id: str,
        code: str,
        timeout_seconds: float = 30.0,
    ) -> str:
        """Send a single Jupyter `execute_request` over the kernel WebSocket and wait for reply."""
        import websockets

        ws_base = proxy_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        session_id = uuid.uuid4().hex
        msg_id = uuid.uuid4().hex
        ws_url = f"{ws_base}/api/kernels/{kernel_id}/channels?session_id={session_id}"
        headers = {
            "X-Colab-Runtime-Proxy-Token": proxy_token,
            "X-Colab-Client-Agent": "colab-cli",
        }
        execute_msg = {
            "header": {
                "msg_id": msg_id,
                "username": "novelova",
                "session": session_id,
                "date": datetime.now(UTC).isoformat(),
                "msg_type": "execute_request",
                "version": "5.3",
            },
            "parent_header": {},
            "metadata": {},
            "content": {
                "code": code,
                "silent": False,
                "store_history": False,
                "user_expressions": {},
                "allow_stdin": False,
                "stop_on_error": True,
            },
            "channel": "shell",
        }

        stdout_chunks: list[str] = []
        async with websockets.connect(
            ws_url,
            additional_headers=headers,
            open_timeout=20.0,
            close_timeout=5.0,
        ) as ws:
            await ws.send(json.dumps(execute_msg))

            async def _wait_for_reply() -> None:
                async for raw in ws:
                    if not isinstance(raw, str):
                        continue
                    data = json.loads(raw)
                    parent_id = (data.get("parent_header") or {}).get("msg_id")
                    if parent_id != msg_id:
                        continue
                    msg_type = data.get("msg_type") or (data.get("header") or {}).get("msg_type")
                    content = data.get("content") or {}
                    if msg_type == "stream" and content.get("text"):
                        stdout_chunks.append(str(content["text"]))
                    elif msg_type == "error":
                        ename = content.get("ename", "Error")
                        evalue = content.get("evalue", "")
                        raise ValidationError(f"Colab kernel execution error ({ename}): {evalue}")
                    elif msg_type == "execute_reply":
                        if content.get("status") == "error":
                            ename = content.get("ename", "Error")
                            evalue = content.get("evalue", "")
                            raise ValidationError(
                                f"Colab kernel execute_reply error ({ename}): {evalue}"
                            )
                        return

            await asyncio.wait_for(_wait_for_reply(), timeout=timeout_seconds)

        return "".join(stdout_chunks)

    @classmethod
    async def _release_active_assignments(
        cls,
        client: httpx.AsyncClient,
        access_token: str,
    ) -> int:
        """Query Colab active runtime assignments and unassign them to clear HTTP 412 limits."""
        released = 0
        try:
            resp = await client.get(
                f"{COLAB_DOMAIN}/tun/m/assignments",
                params={"authuser": "0"},
                headers=cls._colab_headers(access_token),
            )
            if resp.status_code != 200:
                return 0
            data = json.loads(strip_colab_xssi_prefix(resp.text))
            assignments = data.get("assignments") or []
            for item in assignments:
                endpoint = item.get("endpoint")
                if not endpoint:
                    continue
                unassign_url = f"{COLAB_DOMAIN}/tun/m/unassign/{endpoint}"
                get_r = await client.get(
                    unassign_url,
                    params={"authuser": "0"},
                    headers=cls._colab_headers(access_token),
                )
                if get_r.status_code == 200:
                    tok = json.loads(strip_colab_xssi_prefix(get_r.text)).get("token")
                    if tok:
                        post_r = await client.post(
                            unassign_url,
                            params={"authuser": "0"},
                            headers=cls._colab_headers(access_token, {"X-Goog-Colab-Token": tok}),
                        )
                        if post_r.status_code == 200:
                            released += 1
                            logger.info(
                                "Released stale Colab runtime '%s' after HTTP 412", endpoint
                            )
        except Exception as exc:
            logger.warning("Could not release active Colab assignments: %s", exc)
        return released

    @classmethod
    async def unassign_runtime(cls, account: ColabAccountModel, endpoint: str) -> bool:
        """Terminate and release a Colab GPU runtime so compute units stop billing immediately."""
        if not endpoint:
            return False
        try:
            raw_json = decrypt_secret(account.encrypted_credentials)
            creds = parse_colab_credentials(raw_json)
            access_token = await refresh_colab_access_token(creds)
            url = f"{COLAB_DOMAIN}/tun/m/unassign/{endpoint}"
            async with httpx.AsyncClient(timeout=20.0) as client:
                get_resp = await client.get(
                    url,
                    params={"authuser": "0"},
                    headers=cls._colab_headers(access_token),
                )
                if get_resp.status_code == 200:
                    tok = json.loads(strip_colab_xssi_prefix(get_resp.text)).get("token")
                    if tok:
                        post_resp = await client.post(
                            url,
                            params={"authuser": "0"},
                            headers=cls._colab_headers(access_token, {"X-Goog-Colab-Token": tok}),
                        )
                        logger.info(
                            "Unassigned Colab runtime '%s' (HTTP %d)",
                            endpoint,
                            post_resp.status_code,
                        )
                        return post_resp.status_code == 200
        except Exception as exc:
            logger.warning("Failed to unassign Colab runtime '%s': %s", endpoint, exc)
        return False
