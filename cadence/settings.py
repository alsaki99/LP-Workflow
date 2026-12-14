"""Application settings. The only module that reads the environment."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings read from environment variables with the CADENCE_ prefix."""

    model_config = SettingsConfigDict(
        env_prefix="CADENCE_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["dev", "test", "production"] = "dev"
    secret_key: str | None = None
    database_url: str = "sqlite:///data/cadence.db"
    config_dir: Path = Path("config")
    data_dir: Path = Path("data")
    outbox_dir: Path = Path("outbox")
    auth_mode: Literal["dev", "none", "sso", "demo"] = "dev"
    demo_username: str = ""
    demo_password: SecretStr | None = None
    base_url: str = "http://localhost:8000"
    ai_analysis_url: str = ""
    import_mode: Literal["initial", "recurring"] = "initial"
    stale_data_hours: int = 30
    email_backend: Literal["file", "smtp", "disabled"] = "file"
    email_from: str = "cadence@example.com"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    digest_max_items: int = 25
    timezone: str = "America/New_York"
    feature_lessons: bool = True
    max_upload_mb: int = 20
    session_hours: float = 12  # idle time before signing in again; activity extends it

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @field_validator("ai_analysis_url")
    @classmethod
    def _safe_analysis_url(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("AI_ANALYSIS_URL must be an https URL")
        return value

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Tests construct Settings directly instead."""
    return Settings()
