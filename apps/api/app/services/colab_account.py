import base64
import hashlib
import json
import secrets
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx
from app.core.config import settings
from app.core.security import decrypt_secret, encrypt_secret
from app.models.colab_account import ColabAccountModel
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.colab_account")

COLAB_DOMAIN = "https://colab.research.google.com"
COLAB_CCU_URL = f"{COLAB_DOMAIN}/tun/m/ccu-info"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
COLAB_OAUTH_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
COLAB_OAUTH_REMOTE_REDIRECT_URI = "https://sdk.cloud.google.com/applicationdefaultauthcode.html"
COLAB_OAUTH_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/colaboratory",
    "https://www.googleapis.com/auth/drive.file",
]

# Short-lived in-memory PKCE verifier store keyed by OAuth state token
_PENDING_OAUTH_STATES: dict[str, tuple[str, float]] = {}


def get_colab_oauth_client_config() -> tuple[str, str]:
    """Resolve Google Colab OAuth2 client_id and client_secret from env or installed colab_cli."""
    if settings.COLAB_OAUTH_CLIENT_ID and settings.COLAB_OAUTH_CLIENT_SECRET:
        return settings.COLAB_OAUTH_CLIENT_ID.strip(), settings.COLAB_OAUTH_CLIENT_SECRET.strip()

    try:
        from importlib import resources

        raw = resources.files("colab_cli").joinpath("oauth_config.json").read_text(encoding="utf-8")
        inst = json.loads(raw).get("installed", {})
        cid = inst.get("client_id")
        csec = inst.get("client_secret")
        if cid and csec:
            return str(cid), str(csec)
    except Exception:
        pass

    raise ValidationError(
        "Google Colab OAuth is not configured on this server. "
        "Set COLAB_OAUTH_CLIENT_ID and COLAB_OAUTH_CLIENT_SECRET in your server environment, "
        "or import your local token with `novelova colab import-local`."
    )


def build_colab_oauth_start_url() -> dict[str, str]:
    """
    Build Google's official Copy-Code OAuth2 authorization URL (same flow as `gcloud` / `colab-cli`)
    using PKCE S256 so users can authorize from any browser and paste back the code.
    """
    client_id, _ = get_colab_oauth_client_config()
    state = secrets.token_urlsafe(24)
    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    # Prune stale states older than 15 minutes
    now_ts = datetime.now(UTC).timestamp()
    for k, (_, ts) in list(_PENDING_OAUTH_STATES.items()):
        if now_ts - ts > 900:
            _PENDING_OAUTH_STATES.pop(k, None)
    _PENDING_OAUTH_STATES[state] = (code_verifier, now_ts)

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": COLAB_OAUTH_REMOTE_REDIRECT_URI,
        "scope": " ".join(COLAB_OAUTH_SCOPES),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "token_usage": "remote",
    }
    auth_url = f"{COLAB_OAUTH_AUTH_URI}?{urlencode(params)}"
    return {
        "auth_url": auth_url,
        "state": state,
        "redirect_uri": COLAB_OAUTH_REMOTE_REDIRECT_URI,
    }


async def exchange_colab_oauth_code(
    code: str,
    state: str | None = None,
) -> tuple[str, str | None]:
    """
    Exchange an authorization code from Google's Copy-Code OAuth page for an authorized-user
    OAuth2 credentials JSON string (containing `refresh_token`) and the user's Google email.
    """
    client_id, client_secret = get_colab_oauth_client_config()
    clean_code = code.strip()
    if not clean_code:
        raise ValidationError("Authorization code cannot be empty.")

    token_data: dict[str, str] = {
        "code": clean_code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": COLAB_OAUTH_REMOTE_REDIRECT_URI,
        "grant_type": "authorization_code",
    }
    if state and state in _PENDING_OAUTH_STATES:
        code_verifier, _ = _PENDING_OAUTH_STATES.pop(state)
        token_data["code_verifier"] = code_verifier

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(DEFAULT_TOKEN_URI, data=token_data)
        if resp.status_code != 200:
            raise ValidationError(
                f"Google OAuth code exchange failed ({resp.status_code}): {resp.text[:250]}"
            )
        payload = resp.json()
        refresh_token = payload.get("refresh_token")
        access_token = payload.get("access_token")
        if not refresh_token:
            raise ValidationError(
                "Google did not return a refresh_token. Please re-run Sign in with Google and approve consent."
            )

        email: str | None = None
        if access_token:
            try:
                uinfo = await client.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if uinfo.status_code == 200:
                    email = uinfo.json().get("email")
            except Exception:
                pass

    creds_json = json.dumps(
        {
            "token": access_token or "",
            "refresh_token": refresh_token,
            "token_uri": DEFAULT_TOKEN_URI,
            "client_id": client_id,
            "client_secret": client_secret,
            "scopes": COLAB_OAUTH_SCOPES,
            "account": email or "",
        }
    )
    return creds_json, email


def strip_colab_xssi_prefix(text: str) -> str:
    """Colab API responses begin with Google's `)]}'\\n` XSSI guard prefix."""
    cleaned = text.lstrip()
    if cleaned.startswith(")]}'"):
        cleaned = cleaned[4:].lstrip()
    return cleaned


def parse_colab_credentials(raw_json: str) -> dict[str, Any]:
    """Validate and parse a Google OAuth2 authorized user JSON string."""
    try:
        data = json.loads(raw_json)
    except Exception as exc:
        raise ValidationError(f"Invalid OAuth credentials JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ValidationError("OAuth credentials must be a JSON object.")

    missing = [k for k in ("refresh_token", "client_id", "client_secret") if not data.get(k)]
    if missing:
        raise ValidationError(
            f"OAuth credentials JSON is missing required field(s): {', '.join(missing)}"
        )
    if not data.get("token_uri"):
        data["token_uri"] = DEFAULT_TOKEN_URI
    return data


def mask_colab_credentials(raw_json: str) -> str:
    """Return a safely masked representation of stored OAuth credentials."""
    try:
        data = json.loads(raw_json)
        rt = str(data.get("refresh_token") or "")
        if len(rt) > 10:
            return f"oauth:{rt[:4]}••••••••{rt[-4:]}"
        return "oauth:••••••••"
    except Exception:
        return "•••••••• (re-enter credentials)"


async def refresh_colab_access_token(creds: dict[str, Any]) -> str:
    """Exchange stored OAuth2 refresh_token for a fresh Google access token."""
    token_uri = creds.get("token_uri") or DEFAULT_TOKEN_URI
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            token_uri,
            data={
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "refresh_token": creds["refresh_token"],
                "grant_type": "refresh_token",
            },
        )
    if resp.status_code != 200:
        detail = resp.text[:250]
        raise ValidationError(
            f"Failed to refresh Google OAuth token ({resp.status_code}): {detail}"
        )
    payload = resp.json()
    access_token = payload.get("access_token")
    if not access_token:
        raise ValidationError("Google OAuth token refresh response missing access_token.")
    return str(access_token)


async def verify_colab_credentials(label: str, raw_json: str) -> dict[str, Any]:
    """
    Verify Google Colab OAuth2 credentials by refreshing the token and probing
    Colab's `/tun/m/ccu-info` endpoint for live compute-unit balance.
    """
    try:
        creds = parse_colab_credentials(raw_json)
        access_token = await refresh_colab_access_token(creds)
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                COLAB_CCU_URL,
                params={"authuser": "0"},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                    "X-Colab-Client-Agent": "colab-cli",
                },
            )
        if resp.status_code != 200:
            return {
                "success": False,
                "label": label,
                "message": f"Colab API returned HTTP {resp.status_code}: {resp.text[:200]}",
                "compute_units_balance": 0.0,
                "usage_rate": 0.0,
                "active_assignments": 0,
            }

        ccu = json.loads(strip_colab_xssi_prefix(resp.text))
        balance = float(ccu.get("currentBalance", 0.0) or 0.0)
        rate = float(ccu.get("consumptionRateHourly", 0.0) or 0.0)
        assignments = ccu.get("assignmentsCount", 0)
        if isinstance(assignments, list):
            assignments = len(assignments)
        assignments_int = int(assignments or 0)
        return {
            "success": True,
            "label": label,
            "message": f"Connected! Balance: {balance:.2f} compute units (active: {assignments_int})",
            "compute_units_balance": round(balance, 2),
            "usage_rate": round(rate, 2),
            "active_assignments": assignments_int,
        }
    except ValidationError as ve:
        return {
            "success": False,
            "label": label,
            "message": str(ve.message if hasattr(ve, "message") else ve),
            "compute_units_balance": 0.0,
            "usage_rate": 0.0,
            "active_assignments": 0,
        }
    except Exception as exc:
        logger.warning("Colab verification error for '%s': %s", label, exc)
        return {
            "success": False,
            "label": label,
            "message": f"Colab connection error: {exc}",
            "compute_units_balance": 0.0,
            "usage_rate": 0.0,
            "active_assignments": 0,
        }


class ColabAccountService:
    @classmethod
    async def list_accounts(cls, db: AsyncSession, user_id: str) -> list[ColabAccountModel]:
        stmt = (
            select(ColabAccountModel)
            .where(ColabAccountModel.user_id == user_id)
            .order_by(ColabAccountModel.priority.asc(), ColabAccountModel.created_at.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    @classmethod
    async def get_summary(cls, db: AsyncSession, user_id: str) -> dict[str, Any]:
        accounts = await cls.list_accounts(db, user_id)
        active = [a for a in accounts if a.is_active]
        available = [a for a in active if a.status == "available"]
        in_use = [a for a in active if a.status == "in_use"]
        exhausted = [a for a in active if a.status == "exhausted"]
        total_cu = round(sum(float(a.compute_units_balance or 0.0) for a in active), 2)
        return {
            "total_accounts": len(accounts),
            "active_accounts": len(active),
            "available_accounts": len(available),
            "in_use_accounts": len(in_use),
            "exhausted_accounts": len(exhausted),
            "total_compute_units": total_cu,
        }

    @classmethod
    async def create_account(
        cls,
        db: AsyncSession,
        user_id: str,
        label: str,
        credentials_json: str,
        default_gpu: str = "T4",
        priority: int = 1,
        is_active: bool = True,
        verify_first: bool = True,
    ) -> ColabAccountModel:
        clean_label = label.strip()
        parsed = parse_colab_credentials(credentials_json)
        normalized_json = json.dumps(parsed)

        balance = 0.0
        rate = 0.0
        assignments = 0
        status = "available"
        if verify_first:
            check = await verify_colab_credentials(clean_label, normalized_json)
            if not check["success"]:
                raise ValidationError(f"Colab verification failed: {check['message']}")
            balance = check["compute_units_balance"]
            rate = check["usage_rate"]
            assignments = check["active_assignments"]

        account = ColabAccountModel(
            user_id=user_id,
            label=clean_label,
            encrypted_credentials=encrypt_secret(normalized_json),
            default_gpu=(default_gpu or "T4").upper(),
            priority=priority,
            is_active=is_active,
            status=status,
            compute_units_balance=balance,
            usage_rate=rate,
            active_assignments=assignments,
        )
        db.add(account)
        await db.commit()
        await db.refresh(account)
        return account

    @classmethod
    async def update_account(
        cls,
        db: AsyncSession,
        user_id: str,
        account_id: str,
        label: str | None = None,
        credentials_json: str | None = None,
        default_gpu: str | None = None,
        priority: int | None = None,
        is_active: bool | None = None,
        status: str | None = None,
        verify_first: bool = True,
    ) -> ColabAccountModel:
        account = await db.get(ColabAccountModel, account_id)
        if not account or account.user_id != user_id:
            raise NotFoundError(f"Colab account '{account_id}' not found")

        if label is not None:
            account.label = label.strip()
        if default_gpu is not None:
            account.default_gpu = default_gpu.upper()
        if priority is not None:
            account.priority = priority
        if is_active is not None:
            account.is_active = is_active
        if status is not None:
            account.status = status

        if credentials_json is not None and credentials_json.strip():
            parsed = parse_colab_credentials(credentials_json)
            normalized_json = json.dumps(parsed)
            if verify_first:
                check = await verify_colab_credentials(account.label, normalized_json)
                if not check["success"]:
                    raise ValidationError(f"Colab verification failed: {check['message']}")
                account.compute_units_balance = check["compute_units_balance"]
                account.usage_rate = check["usage_rate"]
                account.active_assignments = check["active_assignments"]
            account.encrypted_credentials = encrypt_secret(normalized_json)

        await db.commit()
        await db.refresh(account)
        return account

    @classmethod
    async def delete_account(cls, db: AsyncSession, user_id: str, account_id: str) -> None:
        account = await db.get(ColabAccountModel, account_id)
        if not account or account.user_id != user_id:
            raise NotFoundError(f"Colab account '{account_id}' not found")
        await db.delete(account)
        await db.commit()

    @classmethod
    async def test_account(cls, db: AsyncSession, user_id: str, account_id: str) -> dict[str, Any]:
        account = await db.get(ColabAccountModel, account_id)
        if not account or account.user_id != user_id:
            raise NotFoundError(f"Colab account '{account_id}' not found")
        raw_json = decrypt_secret(account.encrypted_credentials)
        result = await verify_colab_credentials(account.label, raw_json)
        if result["success"]:
            balance = float(result["compute_units_balance"] or 0.0)
            account.compute_units_balance = balance
            account.usage_rate = result["usage_rate"]
            account.active_assignments = result["active_assignments"]
            if balance > 0.0 and account.status in ("failed", "exhausted"):
                account.status = "available"
            elif balance <= 0.0 and account.status != "in_use":
                account.status = "exhausted"
        else:
            account.status = "failed"
        await db.commit()
        return result

    @classmethod
    async def select_available_account(
        cls,
        db: AsyncSession,
        user_id: str,
        colab_account_id: str | None = None,
    ) -> ColabAccountModel:
        if colab_account_id:
            acc = await db.get(ColabAccountModel, colab_account_id)
            if not acc or acc.user_id != user_id:
                raise NotFoundError(f"Colab account '{colab_account_id}' not found")
            return acc
        accounts = await cls.list_accounts(db, user_id)
        active = [a for a in accounts if a.is_active]
        if not active:
            raise ValidationError(
                "No active Google Colab account configured. Add one in Profile -> Google Colab."
            )
        available = [a for a in active if a.status == "available"]
        return available[0] if available else active[0]

    @classmethod
    async def mark_used(cls, db: AsyncSession, account: ColabAccountModel, status: str) -> None:
        account.status = status
        account.last_used_at = datetime.now(UTC)
        await db.commit()
