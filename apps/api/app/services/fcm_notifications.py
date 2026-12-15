"""Firebase Cloud Messaging (FCM HTTP v1) async push notification service.

Uses Google OAuth2 Service Account JWT assertion (signed with PyJWT + cryptography)
so zero extra heavy SDKs are required. Gracefully no-ops when FCM is not configured.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import jwt
from app.core.config import settings
from app.core.http import get_http_client
from app.db.session import get_session_factory
from app.models.fcm_token import FcmDeviceTokenModel
from novelova_core.logging import setup_logger
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.fcm")

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"


def utc_now() -> datetime:
    return datetime.now(UTC)


class FcmNotificationService:
    _cached_access_token: str | None = None
    _cached_token_expiry: float = 0.0
    _token_lock: asyncio.Lock | None = None

    @classmethod
    def _get_lock(cls) -> asyncio.Lock:
        if cls._token_lock is None:
            cls._token_lock = asyncio.Lock()
        return cls._token_lock

    @classmethod
    def is_configured(cls) -> bool:
        return settings.is_fcm_configured

    @classmethod
    def _normalize_private_key(cls, raw_key: str) -> str:
        # Handle escaped "\n" in single-line .env values
        key = raw_key.strip()
        if (key.startswith('"') and key.endswith('"')) or (
            key.startswith("'") and key.endswith("'")
        ):
            key = key[1:-1]
        return key.replace("\\n", "\n")

    @classmethod
    async def _get_access_token(cls) -> str | None:
        if not cls.is_configured():
            return None

        now = time.time()
        if cls._cached_access_token and now < cls._cached_token_expiry - 60:
            return cls._cached_access_token

        async with cls._get_lock():
            now = time.time()
            if cls._cached_access_token and now < cls._cached_token_expiry - 60:
                return cls._cached_access_token

            assert settings.FCM_CLIENT_EMAIL and settings.FCM_PRIVATE_KEY
            private_key = cls._normalize_private_key(settings.FCM_PRIVATE_KEY)
            iat = int(now)
            exp = iat + 3600
            assertion = jwt.encode(
                {
                    "iss": settings.FCM_CLIENT_EMAIL,
                    "scope": FCM_SCOPE,
                    "aud": GOOGLE_TOKEN_URI,
                    "iat": iat,
                    "exp": exp,
                },
                private_key,
                algorithm="RS256",
            )

            client = get_http_client()
            resp = await client.post(
                GOOGLE_TOKEN_URI,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
                timeout=15.0,
            )
            if resp.status_code != 200:
                logger.warning(
                    "FCM OAuth2 token exchange failed (%s): %s",
                    resp.status_code,
                    resp.text[:300],
                )
                return None

            payload = resp.json()
            access_token = payload.get("access_token")
            expires_in = int(payload.get("expires_in", 3500))
            if not access_token:
                return None

            cls._cached_access_token = access_token
            cls._cached_token_expiry = now + expires_in
            return access_token

    @classmethod
    async def register_token(
        cls,
        *,
        user_id: str,
        token: str,
        device_label: str | None = None,
        user_agent: str | None = None,
        db: AsyncSession,
    ) -> FcmDeviceTokenModel:
        cleaned = token.strip()
        existing = (
            await db.execute(
                select(FcmDeviceTokenModel).where(FcmDeviceTokenModel.token == cleaned)
            )
        ).scalar_one_or_none()
        if existing:
            existing.user_id = user_id
            existing.device_label = device_label or existing.device_label
            existing.user_agent = user_agent or existing.user_agent
            existing.last_seen_at = utc_now()
            await db.flush()
            return existing

        record = FcmDeviceTokenModel(
            user_id=user_id,
            token=cleaned,
            device_label=device_label,
            user_agent=user_agent,
        )
        db.add(record)
        await db.flush()
        return record

    @classmethod
    async def unregister_token(
        cls,
        *,
        user_id: str,
        token: str,
        db: AsyncSession,
    ) -> bool:
        res = await db.execute(
            delete(FcmDeviceTokenModel).where(
                FcmDeviceTokenModel.user_id == user_id,
                FcmDeviceTokenModel.token == token.strip(),
            )
        )
        return (res.rowcount or 0) > 0

    @classmethod
    async def send_to_user(
        cls,
        *,
        user_id: str,
        title: str,
        body: str,
        data: dict[str, Any] | None = None,
        click_url: str | None = None,
    ) -> dict[str, int]:
        """Send an FCM push notification to all registered devices for a user.

        Never raises; returns delivery counts and prunes dead/unregistered tokens.
        """
        if not cls.is_configured():
            return {"sent": 0, "failed": 0, "pruned": 0}

        try:
            factory = get_session_factory()
            async with factory() as db:
                tokens = list(
                    (
                        await db.execute(
                            select(FcmDeviceTokenModel.token).where(
                                FcmDeviceTokenModel.user_id == user_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            if not tokens:
                return {"sent": 0, "failed": 0, "pruned": 0}

            access_token = await cls._get_access_token()
            if not access_token:
                return {"sent": 0, "failed": len(tokens), "pruned": 0}

            url = f"https://fcm.googleapis.com/v1/projects/{settings.FCM_PROJECT_ID}/messages:send"
            str_data = {str(k): str(v) for k, v in (data or {}).items() if v is not None}
            if click_url:
                str_data["url"] = click_url

            sent = 0
            failed = 0
            dead_tokens: list[str] = []
            client = get_http_client()

            for token in tokens:
                message_payload: dict[str, Any] = {
                    "message": {
                        "token": token,
                        "notification": {
                            "title": title,
                            "body": body,
                        },
                        "data": str_data,
                        "webpush": {
                            "notification": {
                                "title": title,
                                "body": body,
                                "icon": "/favicon.ico",
                            },
                            "fcm_options": {"link": click_url or "/projects"},
                        },
                    }
                }
                try:
                    resp = await client.post(
                        url,
                        json=message_payload,
                        headers={
                            "Authorization": f"Bearer {access_token}",
                            "Content-Type": "application/json",
                        },
                        timeout=10.0,
                    )
                    if 200 <= resp.status_code < 300:
                        sent += 1
                    else:
                        failed += 1
                        body_text = resp.text or ""
                        if resp.status_code in (404, 410) or "UNREGISTERED" in body_text:
                            dead_tokens.append(token)
                        else:
                            logger.warning(
                                "FCM send failed (%s): %s",
                                resp.status_code,
                                body_text[:250],
                            )
                except Exception as send_exc:
                    failed += 1
                    logger.warning("FCM request error for user %s: %s", user_id, send_exc)

            if dead_tokens:
                async with factory() as db:
                    await db.execute(
                        delete(FcmDeviceTokenModel).where(
                            FcmDeviceTokenModel.token.in_(dead_tokens)
                        )
                    )
                    await db.commit()

            return {"sent": sent, "failed": failed, "pruned": len(dead_tokens)}
        except Exception as exc:
            logger.warning("FCM send_to_user error for %s: %s", user_id, exc)
            return {"sent": 0, "failed": 0, "pruned": 0}

    @classmethod
    def notify_job_event_background(
        cls,
        *,
        user_id: str,
        title: str,
        body: str,
        job_id: str,
        job_type: str,
        status: str,
        project_id: str | None = None,
    ) -> None:
        """Fire-and-forget wrapper to push a job completion/failure notification via FCM."""
        if not cls.is_configured():
            return
        click_url = f"/projects/{project_id}" if project_id else "/projects"
        try:
            asyncio.create_task(
                cls.send_to_user(
                    user_id=user_id,
                    title=title,
                    body=body,
                    data={
                        "job_id": job_id,
                        "job_type": job_type,
                        "status": status,
                        "project_id": project_id or "",
                    },
                    click_url=click_url,
                )
            )
        except RuntimeError:
            # No running event loop
            pass
