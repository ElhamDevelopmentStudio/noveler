from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.fcm_token import FcmDeviceTokenModel
from app.models.user import UserModel
from app.services.fcm_notifications import FcmNotificationService
from fastapi import APIRouter, Depends, Request
from novelova_core.models import ApiResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


class FcmRegisterTokenRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=512)
    device_label: str | None = Field(default=None, max_length=255)


class FcmUnregisterTokenRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=512)


@router.get("/fcm/status", response_model=ApiResponse[dict])
async def get_fcm_status(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return whether server-side FCM push is configured and how many devices this user has."""
    token_count = int(
        (
            await db.execute(
                select(func.count(FcmDeviceTokenModel.id)).where(
                    FcmDeviceTokenModel.user_id == current_user.id
                )
            )
        ).scalar()
        or 0
    )
    return ApiResponse(
        data={
            "fcm_configured": FcmNotificationService.is_configured(),
            "registered_devices": token_count,
        },
        message="FCM status retrieved",
    )


@router.post("/fcm/tokens", response_model=ApiResponse[dict])
async def register_fcm_token(
    payload: FcmRegisterTokenRequest,
    request: Request,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Register or refresh a browser/device FCM push notification token."""
    user_agent = request.headers.get("user-agent", "")[:500] or None
    record = await FcmNotificationService.register_token(
        user_id=current_user.id,
        token=payload.token,
        device_label=payload.device_label,
        user_agent=user_agent,
        db=db,
    )
    await db.commit()
    return ApiResponse(
        data={
            "id": record.id,
            "registered": True,
            "fcm_configured": FcmNotificationService.is_configured(),
        },
        message="Push notification device registered",
    )


@router.delete("/fcm/tokens", response_model=ApiResponse[dict])
async def unregister_fcm_token(
    payload: FcmUnregisterTokenRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Unregister a browser/device FCM push notification token."""
    removed = await FcmNotificationService.unregister_token(
        user_id=current_user.id,
        token=payload.token,
        db=db,
    )
    await db.commit()
    return ApiResponse(
        data={"removed": removed},
        message="Push notification device unregistered",
    )


@router.post("/fcm/test", response_model=ApiResponse[dict])
async def send_test_fcm_notification(
    current_user: UserModel = Depends(get_current_user),
):
    """Send a test FCM push notification to all registered devices for the current user."""
    if not FcmNotificationService.is_configured():
        return ApiResponse(
            data={"sent": 0, "failed": 0, "fcm_configured": False},
            message="FCM is not configured on the server yet. Add FCM_* variables to .env.",
        )
    result = await FcmNotificationService.send_to_user(
        user_id=current_user.id,
        title="Novelova Notifications Active",
        body="You'll now receive push alerts when long-running jobs finish or need attention.",
        data={"type": "test"},
        click_url="/projects",
    )
    return ApiResponse(
        data={**result, "fcm_configured": True},
        message=f"Test notification dispatched ({result['sent']} sent)",
    )
