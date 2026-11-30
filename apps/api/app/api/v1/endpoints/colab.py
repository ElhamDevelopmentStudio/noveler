from app.api.deps import get_current_user
from app.core.security import decrypt_secret
from app.db.session import get_db
from app.models.colab_account import ColabAccountModel
from app.models.user import UserModel
from app.schemas.colab import (
    ColabAccountCreate,
    ColabAccountResponse,
    ColabAccountTestResponse,
    ColabAccountUpdate,
    ColabDirectTestRequest,
    ColabOAuthExchangeRequest,
    ColabOAuthStartResponse,
    ColabPoolSummaryResponse,
)
from app.services.colab_account import (
    ColabAccountService,
    build_colab_oauth_start_url,
    exchange_colab_oauth_code,
    mask_colab_credentials,
    verify_colab_credentials,
)
from fastapi import APIRouter, Depends
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


def colab_account_to_response(account: ColabAccountModel) -> ColabAccountResponse:
    try:
        raw_creds = decrypt_secret(account.encrypted_credentials)
        creds_masked = mask_colab_credentials(raw_creds)
    except Exception:
        creds_masked = "•••••••• (re-enter credentials)"
    return ColabAccountResponse(
        id=account.id,
        label=account.label,
        credentials_masked=creds_masked,
        default_gpu=account.default_gpu or "T4",
        priority=account.priority,
        is_active=account.is_active,
        status=account.status,
        compute_units_balance=float(account.compute_units_balance or 0.0),
        usage_rate=float(account.usage_rate or 0.0),
        active_assignments=int(account.active_assignments or 0),
        last_used_at=account.last_used_at,
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


@router.get("/accounts", response_model=ApiResponse[list[ColabAccountResponse]])
async def list_colab_accounts(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all configured Google Colab accounts for current user."""
    accounts = await ColabAccountService.list_accounts(db, current_user.id)
    return ApiResponse(
        data=[colab_account_to_response(acc) for acc in accounts],
        message="Google Colab accounts retrieved successfully",
    )


@router.get("/summary", response_model=ApiResponse[ColabPoolSummaryResponse])
async def get_colab_pool_summary(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get high-level Google Colab pool capacity and compute-unit balance."""
    summary = await ColabAccountService.get_summary(db, current_user.id)
    return ApiResponse(
        data=ColabPoolSummaryResponse(**summary),
        message="Google Colab pool summary retrieved successfully",
    )


@router.post("/accounts", response_model=ApiResponse[ColabAccountResponse])
async def create_colab_account(
    payload: ColabAccountCreate,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Add and verify a new Google Colab account to the GPU pool."""
    account = await ColabAccountService.create_account(
        db=db,
        user_id=current_user.id,
        label=payload.label,
        credentials_json=payload.credentials_json,
        default_gpu=payload.default_gpu,
        priority=payload.priority,
        is_active=payload.is_active,
        verify_first=payload.verify_first,
    )
    return ApiResponse(
        data=colab_account_to_response(account),
        message=f"Google Colab account '{account.label}' added successfully",
    )


@router.put("/accounts/{account_id}", response_model=ApiResponse[ColabAccountResponse])
@router.patch("/accounts/{account_id}", response_model=ApiResponse[ColabAccountResponse])
async def update_colab_account(
    account_id: str,
    payload: ColabAccountUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update priority, GPU tier, active toggle, or OAuth credentials for an existing Colab account."""
    account = await ColabAccountService.update_account(
        db=db,
        user_id=current_user.id,
        account_id=account_id,
        label=payload.label,
        credentials_json=payload.credentials_json,
        default_gpu=payload.default_gpu,
        priority=payload.priority,
        is_active=payload.is_active,
        status=payload.status,
        verify_first=payload.verify_first,
    )
    return ApiResponse(
        data=colab_account_to_response(account),
        message=f"Google Colab account '{account.label}' updated successfully",
    )


@router.delete("/accounts/{account_id}", response_model=ApiResponse[dict])
async def delete_colab_account(
    account_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove a Google Colab account from the pool."""
    await ColabAccountService.delete_account(db, current_user.id, account_id)
    return ApiResponse(
        data={"deleted_id": account_id},
        message="Google Colab account removed successfully",
    )


@router.post("/accounts/{account_id}/test", response_model=ApiResponse[ColabAccountTestResponse])
async def test_colab_account(
    account_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Refresh OAuth token and check live compute-unit balance for an existing Colab account."""
    res = await ColabAccountService.test_account(db, current_user.id, account_id)
    return ApiResponse(
        data=ColabAccountTestResponse(**res),
        message=res["message"],
    )


@router.post("/test-credentials", response_model=ApiResponse[ColabAccountTestResponse])
async def test_colab_credentials_direct(
    payload: ColabDirectTestRequest,
    current_user: UserModel = Depends(get_current_user),
):
    """Test raw Google Colab OAuth2 credentials JSON before saving."""
    res = await verify_colab_credentials(payload.label, payload.credentials_json)
    return ApiResponse(
        data=ColabAccountTestResponse(**res),
        message=res["message"],
    )


@router.get("/oauth/start", response_model=ApiResponse[ColabOAuthStartResponse])
async def start_colab_oauth(
    current_user: UserModel = Depends(get_current_user),
):
    """Generate Google's official Copy-Code OAuth2 URL for connecting a Google Colab account."""
    res = build_colab_oauth_start_url()
    return ApiResponse(
        data=ColabOAuthStartResponse(**res),
        message="Open the Google authorization URL, approve access, and paste back the code.",
    )


@router.post("/oauth/exchange", response_model=ApiResponse[ColabAccountResponse])
async def exchange_colab_oauth(
    payload: ColabOAuthExchangeRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Exchange a Google OAuth2 authorization code, verify Colab balance, and save the account."""
    creds_json, google_email = await exchange_colab_oauth_code(
        code=payload.code,
        state=payload.state,
    )
    resolved_label = (payload.label or "").strip() or google_email or "Google Colab"
    account = await ColabAccountService.create_account(
        db=db,
        user_id=current_user.id,
        label=resolved_label,
        credentials_json=creds_json,
        default_gpu=payload.default_gpu,
        priority=payload.priority,
        is_active=payload.is_active,
        verify_first=True,
    )
    return ApiResponse(
        data=colab_account_to_response(account),
        message=f"Connected Google Colab account '{account.label}' via OAuth2.",
    )
