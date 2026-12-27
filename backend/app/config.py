from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

HUB_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TIMEZONE = "America/Port-au-Prince"
DEFAULT_SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload "
    "https://www.googleapis.com/auth/youtube.force-ssl"
)


class Settings(BaseSettings):
    app_name: str = "TownTube"
    app_env: str = "development"
    app_base_url: str = "http://localhost:3000"
    database_url: str = "sqlite:///./youtube_hub.db"
    storage_path: str = str(HUB_ROOT / "storage")

    token_encryption_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:3000/api/auth/google/callback"
    google_oauth_scopes: str = DEFAULT_SCOPES

    simulation_mode: bool = False
    upload_chunk_size: int = 8 * 1024 * 1024
    max_video_bytes: int = 2 * 1024 * 1024 * 1024
    max_thumbnail_bytes: int = 2 * 1024 * 1024
    cleanup_source_after_upload: bool = True

    daily_quota_units: int = 10_000
    daily_upload_limit: int = 100

    worker_poll_seconds: float = 2.0
    worker_lease_seconds: int = 1800
    worker_heartbeat_seconds: int = 5
    worker_heartbeat_file: str = ""
    # Single-service hosting (e.g. Render free): run the worker inside the API process.
    embed_worker: bool = False
    # Serve the static Next.js export (frontend/out) from FastAPI when set.
    serve_static_dir: str = ""

    # Single-user access protection. If admin_password is empty, auth is disabled (local dev only).
    admin_password: str = ""
    session_secret: str = ""
    session_ttl_hours: int = 24 * 14
    cookie_secure: bool | None = None

    cors_origins: str = "http://localhost:3000"

    model_config = SettingsConfigDict(
        env_file=(str(HUB_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("cookie_secure", mode="before")
    @classmethod
    def _empty_bool_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    @field_validator("google_oauth_scopes", mode="before")
    @classmethod
    def _default_scopes(cls, value: Any) -> Any:
        if not value or (isinstance(value, str) and not value.strip()):
            return DEFAULT_SCOPES
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
