"""Application settings. The only module that reads the environment."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings read from environment variables with the CADENCE_ prefix."""

    model_config = SettingsConfigDict(
        env_prefix="CADENCE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    env: Literal["dev", "test", "production"] = "dev"
    secret_key: str | None = None
    # CADENCE_DATABASE_URL wins. Otherwise the names a Vercel + Neon integration sets, direct first.
    database_url: str = Field(
        "sqlite:///data/cadence.db",
        validation_alias=AliasChoices(
            "CADENCE_DATABASE_URL", "DATABASE_URL_UNPOOLED", "DATABASE_URL", "POSTGRES_URL"
        ),
    )
    config_dir: Path = Path("config")
    data_dir: Path = Path("data")
    outbox_dir: Path = Path("outbox")
    auth_mode: Literal["dev", "none", "sso", "demo"] = "dev"
    # `real`: the database holds real Light Plan data. Nothing is ever auto-seeded, the synthetic
    # test scenarios and sample files are hidden, and a "Live data" marker shows (docs/REAL_DATA.md).
    data_mode: Literal["synthetic", "real"] = "synthetic"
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
    digest_cutoff_hour: int = Field(default=16, ge=0, le=23)
    timezone: str = "America/New_York"
    feature_lessons: bool = True
    max_upload_mb: int = 20
    # Job attachments (prints and markups). Bytes live outside the web root; see docs/RUNBOOK.md.
    files_dir: Path | None = None  # default: <data_dir>/files
    max_file_mb: int = 20  # per attached file
    max_files_per_save: int = 10
    file_types: str = "pdf,png,jpg"  # allowed kinds, checked against the file's content
    session_hours: float = 12  # idle time before signing in again; activity extends it

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, v: str) -> str:
        """Hosted Postgres hands out postgres:// or postgresql://; SQLAlchemy needs the driver named."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v.removeprefix(prefix)
        return v

    @model_validator(mode="after")
    def _hosted_seed_defaults(self) -> Settings:
        """A hosted demo on Postgres shows the invented 600-project backlog (seed/): it needs the
        seed team and daily imports, unless those were set on purpose."""
        if self.hosted_seed_demo:  # never true in real mode
            if "config_dir" not in self.model_fields_set:
                self.config_dir = Path("seed/config")
            if "import_mode" not in self.model_fields_set:
                self.import_mode = "recurring"
        return self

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
    def files_path(self) -> Path:
        return self.files_dir or self.data_dir / "files"

    @property
    def allowed_file_kinds(self) -> tuple[str, ...]:
        return tuple(k.strip().lower() for k in self.file_types.split(",") if k.strip())

    @property
    def real_data(self) -> bool:
        return self.data_mode == "real"

    @property
    def hosted_seed_demo(self) -> bool:
        """The shared demo kept in a hosted Postgres database (for example Neon through Vercel).
        Never in real data mode: real databases are never seeded."""
        return (
            not self.real_data
            and self.auth_mode == "demo"
            and self.database_url.startswith("postgresql")
        )

    @property
    def demo_workspace(self) -> bool:
        """The synthetic demo experience (role picker, practice import, sample files, scenarios)."""
        return self.auth_mode == "demo" and not self.real_data

    @property
    def memory_database(self) -> bool:
        return self.database_url in {"sqlite://", "sqlite:///:memory:"}

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Tests construct Settings directly instead."""
    return Settings()
