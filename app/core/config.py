"""Application settings, loaded from environment variables / `.env`.

Set `ENV_FILE` to read a different file, or to an empty string to read none (the tests do).
"""

import os
from datetime import time
from functools import lru_cache
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.db_url import normalize_database_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.getenv("ENV_FILE", ".env") or None,
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,  # Settings(s3_bucket=...) works as well as the env names
        hide_input_in_errors=True,  # a bad setting must never print secrets from .env
    )

    app_name: str = "Crediblis API"
    environment: Literal["local", "staging", "production"] = "local"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/crediblis"

    jwt_secret_key: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    # Account security.
    login_max_failures: int = Field(default=5, ge=3, le=20)  # then the account is locked...
    login_lockout_minutes: int = Field(default=15, ge=1, le=1440)  # ...for this long
    rate_limit_enabled: bool = True
    # Proxies in front of the API that append to X-Forwarded-For (e.g. 1 behind one load
    # balancer). 0 trusts no header and uses the direct client address.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    cors_origins: list[str] = []

    storage_backend: Literal["local", "s3"] = "local"
    max_image_size_mb: int = Field(default=5, ge=1, le=20)

    # "local": written to `media_root` and served by the app at `media_url_path`. Development only.
    media_root: str = "media"
    media_url_path: str = "/media"
    media_base_url: str = "http://localhost:8000/media"

    # "s3": AWS S3, or any S3-compatible service (Neon, Cloudflare R2, MinIO, ...) via the
    # endpoint URL. The standard AWS variable names that providers hand out are accepted too.
    s3_bucket: str | None = Field(
        default=None, validation_alias=AliasChoices("S3_BUCKET", "AWS_S3_BUCKET", "BUCKET_NAME")
    )
    s3_region: str | None = Field(
        default=None,
        validation_alias=AliasChoices("S3_REGION", "AWS_REGION", "AWS_DEFAULT_REGION"),
    )
    s3_endpoint_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("S3_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_ENDPOINT_URL"),
    )

    aws_access_key_id: str | None = None
    aws_secret_access_key: SecretStr | None = None
    s3_public_base_url: str | None = None

    # Private files (professionals' licences and certificates), following `storage_backend`.
    private_media_root: str = "media_private"
    private_s3_bucket: str | None = None
    api_base_url: str = "http://localhost:8000"
    signed_url_expire_seconds: int = Field(default=300, ge=30, le=3600)
    max_document_size_mb: int = Field(default=10, ge=1, le=50)

    # Share of the booking fee a professional earns when they complete a booking. Staff can
    # adjust any single earning before it's paid.
    professional_share_percent: int = Field(default=100, ge=0, le=100)

    # Notifications. In-app first; an email follows if the notification is still unread after
    # the delay and the user hasn't been active since (some types email at once).
    frontend_url: str = "http://localhost:3000"  # linked from emails
    notification_email_delay_minutes: int = Field(default=15, ge=0, le=1440)
    last_seen_interval_seconds: int = Field(default=60, ge=10, le=3600)

    # Background jobs. Run the scheduler as its own process (`python -m app.jobs scheduler`),
    # or set SCHEDULER_ENABLED=true to run it inside the API (single-process hosting).
    scheduler_enabled: bool = False
    # Local time zone: daily job times, and where "today" starts in dashboards and reports.
    app_timezone: str = "Africa/Lagos"
    notification_email_interval_seconds: int = Field(default=60, ge=10, le=3600)
    follow_up_reminder_time: time = time(7, 0)  # local time in APP_TIMEZONE

    # Email: "console" logs messages (development); "smtp" works with any provider that
    # offers SMTP (SES, Resend, Mailgun, SendGrid, Postmark, Brevo, Zoho, ...).
    email_backend: Literal["console", "smtp"] = "console"
    email_from: str = "Crediblis <no-reply@localhost>"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=15, gt=0, le=60)

    paystack_secret_key: SecretStr | None = None
    paystack_base_url: str = "https://api.paystack.co"
    paystack_callback_url: str | None = None
    paystack_timeout_seconds: float = Field(default=15, gt=0, le=60)

    @field_validator("app_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown time zone: {value}") from exc
        return value

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @model_validator(mode="after")
    def _check_storage(self) -> Self:
        if self.storage_backend == "s3":
            if not (self.s3_bucket and self.private_s3_bucket and self.s3_region):
                raise ValueError(
                    "STORAGE_BACKEND=s3 needs S3_BUCKET, PRIVATE_S3_BUCKET and S3_REGION"
                )
            if self.private_s3_bucket == self.s3_bucket:
                raise ValueError("PRIVATE_S3_BUCKET must not be the public S3_BUCKET")
        if self.email_backend == "smtp" and not self.smtp_host:
            raise ValueError("EMAIL_BACKEND=smtp needs SMTP_HOST")
        if bool(self.aws_access_key_id) != bool(self.aws_secret_access_key):
            raise ValueError("Set both AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or neither")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
