"""Application settings (env-driven). Single source for credentials, paths and runtime knobs.

Loaded once as the module-level ``settings`` singleton from the environment / .env. An admin can
change a few of these at runtime — the models, the daily budget and the mail server
(``services/runtime_settings.py``, which wins over the environment). API keys only ever come from
the environment.
"""

from __future__ import annotations

import base64
import hashlib
from functools import cached_property
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-insecure-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- App ----
    app_name: str = "EduMaton"
    env: str = Field(default="development", alias="SA_ENV")
    debug: bool = Field(default=True, alias="SA_DEBUG")

    # ---- Provider credentials ----
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    replicate_api_token: str = Field(default="", alias="REPLICATE_API_TOKEN")

    # ---- Models ----
    # Chosen by the model-migration eval (backend/evals/model_migration, 2026-10-28): Opus 5.5 at
    # medium effort beat Opus 4.8 at high on every lesson/quiz case; Haiku 5.5 classifies as well as
    # 4.5 at a fraction of the cost. Each call's effort level is set where the call is made.
    model_id: str = Field(default="claude-opus-5-5", alias="SA_MODEL_ID")
    sanitizer_model_id: str = Field(default="claude-haiku-5-5", alias="SA_SANITIZER_MODEL_ID")
    # Answer-key check (app/llm/key_check.py): this model answers every new closed question without
    # seeing its key; a question it answers differently, or finds flawed, is dropped before any
    # learner sees it. Empty turns the check off. Chosen by evals/key_check.py (2026-11-26): Opus 5.5
    # at medium caught 10/10 planted defects with no false alarm and dropped only the 2 flawed
    # questions of 143 stored ones; Haiku 5.5 and Sonnet 5.5 rejected correct Czech spelling items.
    key_check_model_id: str = Field(default="claude-opus-5-5", alias="SA_KEY_CHECK_MODEL_ID")
    # Per-request timeout (seconds) for any single LLM call, so one call can't hang generation.
    llm_request_timeout_s: float = Field(default=120.0, alias="SA_LLM_TIMEOUT_S")
    # Wall-clock budget (seconds) for the whole image phase; past it the lesson is served without
    # the remaining images (they degrade to alt text) rather than making the learner wait.
    # A section's pictures run side by side; a detailed Opus 5.5 diagram takes ~40-55 s.
    visual_phase_budget_s: float = Field(default=150.0, alias="SA_VISUAL_BUDGET_S")
    per_visual_timeout_s: float = Field(default=90.0, alias="SA_PER_VISUAL_TIMEOUT_S")

    # ---- Secrets / admin ----
    app_secret: str = Field(default=_DEV_SECRET, alias="APP_SECRET")
    admin_username: str = Field(default="admin", alias="ADMIN_USERNAME")
    admin_password: str = Field(default="admin", alias="ADMIN_PASSWORD")
    jwt_alg: str = "HS256"
    jwt_expire_minutes: int = 60

    # ---- Persistence / paths ----
    database_url: str = Field(
        default="sqlite+aiosqlite:///./data/schoolautomaton.db", alias="SA_DATABASE_URL"
    )
    data_dir: Path = Field(default=Path("./data"), alias="SA_DATA_DIR")

    # ---- CORS ----
    cors_origins_raw: str = Field(
        default="http://localhost:5173,http://localhost:8080", alias="SA_CORS_ORIGINS"
    )

    # ---- Public URL ----
    # Where the app lives, e.g. https://example.com. Set it when the app moves to a new domain and
    # the old one still reaches this server: opened on any other domain, the app sends the browser
    # here and takes the device's saved data along (frontend lib/domainMove.ts). Empty = no move.
    public_url: str = Field(default="", alias="SA_PUBLIC_URL")

    # ---- Safety / audit ----
    raw_capture_on_flag: bool = Field(default=False, alias="SA_RAW_CAPTURE_ON_FLAG")
    audit_raw_retention_days: int = Field(default=30, alias="SA_AUDIT_RAW_RETENTION_DAYS")

    # ---- Rate limiting ----
    # Generation limits (prompts, generation starts, section fills). Keyed per LEARNER (resume code)
    # when the request carries a valid one, else per client IP; every IP also has a ceiling of
    # ``rate_ip_multiplier`` × these, so rotating codes can't lift one machine past it while a whole
    # classroom behind one school NAT still gets its own per-learner allowance.
    rate_per_min: int = Field(default=20, alias="SA_RATE_PER_MIN")
    rate_per_day: int = Field(default=300, alias="SA_RATE_PER_DAY")
    rate_ip_multiplier: int = Field(default=10, alias="SA_RATE_IP_MULTIPLIER")
    max_prompt_chars: int = 2000
    # Answer submissions (POST /answers, POST /review/{id}) per learner per minute; the tighter
    # second limit applies to answers graded by the AI (free text), each of which is a paid call.
    answer_rate_per_min: int = Field(default=60, alias="SA_ANSWER_RATE_PER_MIN")
    answer_llm_rate_per_min: int = Field(default=20, alias="SA_ANSWER_LLM_RATE_PER_MIN")
    # New anonymous profiles per client IP per hour (a class of ~35 starts at once).
    profile_create_per_hour: int = Field(default=60, alias="SA_PROFILE_CREATE_PER_HOUR")
    # Resume-code guessing: distinct UNKNOWN codes one IP may try per window before new codes get
    # 429 (codes already proven valid from that IP keep working).
    resume_fail_limit: int = Field(default=30, alias="SA_RESUME_FAIL_LIMIT")
    resume_fail_window_s: int = Field(default=600, alias="SA_RESUME_FAIL_WINDOW_S")
    # Admin login: failed attempts per minute (per IP and per username) before an escalating lockout.
    admin_login_fail_limit: int = Field(default=5, alias="SA_ADMIN_LOGIN_FAIL_LIMIT")

    # ---- The school's system: Bakaláři, Edookit (services/bakalari_service.py) ----
    # How often each connected learner's homework and marks are read (minutes); 0 turns the
    # background sync off ("Sync now" still works).
    bakalari_sync_minutes: int = Field(default=180, alias="SA_BAKALARI_SYNC_MINUTES")

    # ---- Mail (services/mail_service.py) ----
    # The SMTP server mail is sent through. Empty host or sender = mail is off. An admin can set all
    # of these on the Settings page; the password is then stored encrypted with APP_SECRET.
    smtp_host: str = Field(default="", alias="SA_SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SA_SMTP_PORT")
    # Never plain text: the login must not cross the network in the clear.
    smtp_security: Literal["starttls", "ssl"] = Field(default="starttls", alias="SA_SMTP_SECURITY")
    smtp_username: str = Field(default="", alias="SA_SMTP_USERNAME")
    smtp_password: str = Field(default="", alias="SA_SMTP_PASSWORD")
    smtp_from: str = Field(default="", alias="SA_SMTP_FROM")
    # Who gets the operator's alerts (services/alert_service.py): a request sent to the support
    # screen, the day's AI budget used up, lessons failing. Editable in admin → Settings → Mail.
    alert_email: str = Field(default="edumaton@edumaton.com", alias="SA_ALERT_EMAIL")

    # ---- Cost guardrails ----
    video_enabled: bool = Field(default=False, alias="SA_VIDEO_ENABLED")
    daily_video_quota: int = Field(default=0, alias="SA_DAILY_VIDEO_QUOTA")
    # Global AI spend cap per UTC day (sum of generation_usage.est_cost_usd). 0 disables the cap.
    daily_budget_usd: float = Field(default=100.0, alias="SA_DAILY_BUDGET_USD")

    # ---- Derived paths ----
    @computed_field  # type: ignore[prop-decorator]
    @property
    def visual_cache_dir(self) -> Path:
        return self.data_dir / "cache" / "visuals"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins_raw.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"

    @cached_property
    def jwt_secret(self) -> str:
        """JWT signing key derived from APP_SECRET (stable across restarts)."""
        return hashlib.sha256(f"jwt::{self.app_secret}".encode()).hexdigest()

    @cached_property
    def fernet_key(self) -> bytes:
        """A urlsafe-base64 32-byte Fernet key derived from APP_SECRET."""
        digest = hashlib.sha256(f"fernet::{self.app_secret}".encode()).digest()
        return base64.urlsafe_b64encode(digest)

    @field_validator("public_url")
    @classmethod
    def _public_url_is_an_origin(cls, value: str) -> str:
        """Only `scheme://host[:port]`: a path or query would be dropped by the move without a word."""
        if not value:
            return value
        parts = urlsplit(value)
        if (
            parts.scheme not in ("http", "https")
            or not parts.netloc
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError("SA_PUBLIC_URL must look like https://example.com (no path)")
        return f"{parts.scheme}://{parts.netloc}"

    @model_validator(mode="after")
    def _guard_production_secrets(self) -> Settings:
        """Fail closed: in production, refuse to boot with default/weak secrets (SPEC §5 / security)."""
        if self.env.lower() == "production":
            problems: list[str] = []
            if self.app_secret == _DEV_SECRET or len(self.app_secret) < 32:
                problems.append("APP_SECRET must be set to a strong (>=32 char) non-default value")
            if self.admin_password in ("", "admin", "change-me-too") or len(self.admin_password) < 8:
                problems.append("ADMIN_PASSWORD must be a strong (>=8 char) non-default value")
            if problems:
                raise ValueError("Insecure production config: " + "; ".join(problems))
        return self

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.visual_cache_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
