import json
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "Novelova API"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"

    # PostgreSQL Database Configuration
    POSTGRES_SERVER: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "novelova"
    DATABASE_URL: str | None = None

    # SQLite fallback toggle for local test environments without running Postgres container
    USE_SQLITE_FALLBACK: bool = True

    # Security & JWT
    SECRET_KEY: str = "novelova-secret-key-for-development-only-replace-in-production-min32chars"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days
    RESET_TOKEN_EXPIRE_MINUTES: int = 60  # 1 hour

    # Seeded Admin User (created on startup if no users exist)
    FIRST_USER_NAME: str = "Elham Dev"
    FIRST_USER_EMAIL: str = "elhamullah.hossaini@gmail.com"
    FIRST_USER_PASSWORD: str = "Admin123!"
    FIRST_USER_HANDLE: str = "elhamdev"
    FIRST_USER_SOCIAL: str = "instagram: _b_dark"

    @property
    def async_database_url(self) -> str:
        if self.DATABASE_URL:
            # ensure asyncpg driver prefix
            if self.DATABASE_URL.startswith("postgresql://"):
                return self.DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
            return self.DATABASE_URL
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@"
            f"{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    # CORS configuration (accepts comma-separated string or JSON list)
    BACKEND_CORS_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, list):
            return [str(i).strip().rstrip("/") for i in v if str(i).strip()]
        if isinstance(v, str):
            raw = v.strip()
            if not raw:
                return []
            # Unwrap outer quotes if a platform/env parser left them on
            if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
                raw = raw[1:-1].strip()
            if raw.startswith("["):
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, list):
                        return [str(i).strip().rstrip("/") for i in parsed if str(i).strip()]
                except json.JSONDecodeError:
                    pass
            return [
                i.strip().strip("\"'").rstrip("/") for i in raw.split(",") if i.strip().strip("\"'")
            ]
        return []

    # Cloudflare R2 Storage Configuration
    R2_ACCOUNT_ID: str | None = None
    R2_ACCESS_KEY_ID: str | None = None
    R2_SECRET_ACCESS_KEY: str | None = None
    R2_BUCKET: str = "novelova"
    R2_REGION: str = "auto"
    R2_ENDPOINT_URL: str | None = None

    @property
    def r2_effective_endpoint(self) -> str | None:
        if self.R2_ENDPOINT_URL:
            return self.R2_ENDPOINT_URL
        if self.R2_ACCOUNT_ID:
            return f"https://{self.R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
        return None

    @property
    def is_r2_configured(self) -> bool:
        return bool(
            self.R2_ACCESS_KEY_ID and self.R2_SECRET_ACCESS_KEY and self.r2_effective_endpoint
        )

    # Google Drive 5TB Storage Vault Configuration
    GDRIVE_ENABLED: bool = False
    GDRIVE_CLIENT_ID: str | None = None
    GDRIVE_CLIENT_SECRET: str | None = None
    GDRIVE_REFRESH_TOKEN: str | None = None
    GDRIVE_ROOT_FOLDER_ID: str | None = None

    @property
    def is_gdrive_configured(self) -> bool:
        return bool(
            self.GDRIVE_ENABLED
            and self.GDRIVE_CLIENT_ID
            and self.GDRIVE_CLIENT_SECRET
            and self.GDRIVE_REFRESH_TOKEN
            and self.GDRIVE_ROOT_FOLDER_ID
        )

    # OpenAI-Compatible LLM Configuration (Stage B Tagging: DeepSeek, Gemini, ModelArts MaaS, etc.)
    DEEPSEEK_API_KEY: str | None = None
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com"
    DEEPSEEK_MODEL: str = "deepseek-chat"
    DEEPSEEK_TIMEOUT_SECONDS: float = 180.0
    DEEPSEEK_MAX_TOKENS: int = 16384
    DEEPSEEK_DISABLE_THINKING: bool = True
    # Conservative retry budgets to prevent paid-API token leaks
    LLM_MAX_NETWORK_ATTEMPTS: int = 2
    LLM_MAX_VALIDATION_RETRIES: int = 1
    LLM_MAX_CHAPTER_RETRIES: int = 1
    TAGGING_CONCURRENCY: int = 4
    TAGGING_WINDOW_SIZE: int = 60

    # Hugging Face Hub Token (optional — used by Kaggle TangoFlux worker for gated VAE weights)
    HF_TOKEN: str | None = None

    # VPS Disk Space Guardrail (halts synthesis & heavy actions when host disk >= threshold)
    DISK_ALERT_THRESHOLD_PERCENT: float = 90.0
    DISK_MONITOR_PATH: str = "/"

    # Google Colab OAuth2 (Copy-Code remote flow via Google's registered Cloud SDK landing page)
    COLAB_OAUTH_CLIENT_ID: str | None = None
    COLAB_OAUTH_CLIENT_SECRET: str | None = None

    # Firebase Cloud Messaging (FCM HTTP v1 Push Notifications)
    FCM_ENABLED: bool = False
    FCM_PROJECT_ID: str | None = None
    FCM_CLIENT_EMAIL: str | None = None
    FCM_PRIVATE_KEY: str | None = None

    @property
    def is_fcm_configured(self) -> bool:
        return bool(
            self.FCM_ENABLED
            and self.FCM_PROJECT_ID
            and self.FCM_CLIENT_EMAIL
            and self.FCM_PRIVATE_KEY
        )

    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
