from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ColabGpuType = Literal["T4", "L4", "A100", "H100"]


class ColabAccountResponse(BaseModel):
    id: str
    label: str
    credentials_masked: str
    default_gpu: str = "T4"
    priority: int
    is_active: bool
    status: str
    compute_units_balance: float = 0.0
    usage_rate: float = 0.0
    active_assignments: int = 0
    last_used_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ColabAccountCreate(BaseModel):
    label: str = Field(
        min_length=1, max_length=120, description="Account display label or Google email"
    )
    credentials_json: str = Field(
        min_length=10,
        description="Google OAuth2 authorized user JSON (refresh_token, client_id, client_secret)",
    )
    default_gpu: ColabGpuType = Field(
        default="T4", description="Default Colab GPU accelerator (T4, L4, A100, H100)"
    )
    priority: int = Field(default=1, ge=1, le=100, description="Dispatch priority (1 = Primary)")
    is_active: bool = Field(
        default=True, description="Whether this account is eligible for GPU dispatch"
    )
    verify_first: bool = Field(
        default=True, description="Whether to verify OAuth & Colab balance before saving"
    )


class ColabAccountUpdate(BaseModel):
    label: str | None = None
    credentials_json: str | None = None
    default_gpu: ColabGpuType | None = None
    priority: int | None = None
    is_active: bool | None = None
    status: str | None = None
    verify_first: bool = True


class ColabAccountTestResponse(BaseModel):
    success: bool
    label: str
    message: str
    compute_units_balance: float = 0.0
    usage_rate: float = 0.0
    active_assignments: int = 0


class ColabPoolSummaryResponse(BaseModel):
    total_accounts: int
    active_accounts: int
    available_accounts: int
    in_use_accounts: int
    exhausted_accounts: int
    total_compute_units: float


class ColabDirectTestRequest(BaseModel):
    label: str = Field(default="Colab Account", min_length=1)
    credentials_json: str = Field(min_length=10)


class ColabOAuthStartResponse(BaseModel):
    auth_url: str
    state: str
    redirect_uri: str


class ColabOAuthExchangeRequest(BaseModel):
    code: str = Field(
        min_length=4, description="Authorization code copied from Google's OAuth page"
    )
    state: str | None = Field(default=None, description="State token returned by /oauth/start")
    label: str | None = Field(
        default=None,
        max_length=120,
        description="Optional account label (defaults to Google email)",
    )
    default_gpu: ColabGpuType = Field(default="T4")
    priority: int = Field(default=1, ge=1, le=100)
    is_active: bool = Field(default=True)
