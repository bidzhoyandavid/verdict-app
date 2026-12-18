"""Конфигурация только из окружения (F7): облако и сервер клиента отличаются переменными."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env лежит в корне репозитория, а бэкенд запускается из backend/. В контейнере
# файла нет — переменные приходят из окружения, и это штатно.
REPO_ROOT = Path(__file__).resolve().parents[2]

# Значения-заглушки (умолчания ниже и dev-.env). В проде с ними стартовать нельзя:
# любой, кто читал публичный репозиторий, знает их.
PLACEHOLDER_SECRETS = frozenset({"", "change-me"})


class AppEnv(StrEnum):
    dev = "dev"
    test = "test"
    prod = "prod"


class DeploymentMode(StrEnum):
    cloud = "cloud"
    self_hosted = "self_hosted"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: AppEnv = AppEnv.dev
    deployment_mode: DeploymentMode = DeploymentMode.cloud
    public_url: str = "http://localhost:5180"
    default_locale: Literal["ru", "en"] = "ru"

    database_url: str = "postgresql://verdict:verdict@localhost:5433/verdict"
    secret_key: SecretStr = SecretStr("change-me")
    encryption_keys: SecretStr = SecretStr("change-me")

    llm_provider: Literal[
        "anthropic", "bedrock", "vertex", "azure_openai", "openai_compatible", "fake"
    ] = "fake"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    # Адрес: ресурс Azure или свой сервер OpenAI-совместимой модели.
    llm_base_url: str = ""
    # Облако клиента: регион Bedrock или Vertex, проект GCP. Ключей здесь нет —
    # доступ в AWS и GCP выдаётся ролью и сервисным аккаунтом (tech-spec 5.4).
    llm_region: str = ""
    llm_project: str = ""
    llm_api_version: str = "2025-04-01-preview"
    llm_timeout_seconds: float = 120.0
    # Запись ответов для `LLM_PROVIDER=fake`: сквозные прогоны (@stage4) должны
    # идти одинаково и без денег, а поведение агента в них — быть настоящим.
    llm_recording: str = ""
    # Потолки цикла ассистента: шагов на одно сообщение и токенов на тест.
    llm_max_steps: int = 12
    llm_max_tokens_per_test: int = 400_000

    # memory — письма складываются в память процесса (тесты); smtp — настоящая
    # отправка, в dev её ловит Mailpit.
    mail_backend: Literal["smtp", "memory"] = "smtp"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_starttls: bool = False
    mail_from: str = "Verdict <no-reply@verdict.local>"

    files_backend: Literal["local", "s3"] = "local"
    files_dir: str = "./data/files"

    license_key: SecretStr = SecretStr("")
    sentry_dsn: SecretStr = SecretStr("")
    telemetry_enabled: bool = False

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # console — для глаз разработчика; в контейнерах json (tech-spec 14.3).
    log_format: Literal["json", "console"] = "json"

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5180"])

    # Вход (tech-spec 7). Сессия продлевается, пока ей пользуются; брошенная
    # истекает через session_ttl_hours.
    session_ttl_hours: int = Field(default=24 * 14, ge=1)
    invite_ttl_days: int = Field(default=7, ge=1)
    reset_ttl_minutes: int = Field(default=60, ge=5)

    # По какому поясу считать рабочие дни в напоминаниях (правило 15.4).
    business_timezone: str = "Europe/Moscow"

    @field_validator("database_url")
    @classmethod
    def _postgres_only(cls, value: str) -> str:
        if not value.startswith(("postgresql://", "postgres://", "postgresql+psycopg://")):
            raise ValueError("DATABASE_URL: поддерживается только PostgreSQL")
        return value

    @field_validator("business_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        # Опечатка должна остановить запуск, а не напоминания через два дня.
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"BUSINESS_TIMEZONE: неизвестный пояс {value}") from error
        return value

    @model_validator(mode="after")
    def _no_placeholders_in_prod(self) -> Settings:
        if self.app_env is not AppEnv.prod:
            return self
        weak = [
            name
            for name, secret in (
                ("SECRET_KEY", self.secret_key),
                ("ENCRYPTION_KEYS", self.encryption_keys),
            )
            if secret.get_secret_value().strip() in PLACEHOLDER_SECRETS
        ]
        if weak:
            raise ValueError(f"APP_ENV=prod с заглушками вместо секретов: {', '.join(weak)}")
        return self

    @property
    def cookie_secure(self) -> bool:
        # По http (локальная разработка) браузер не вернёт Secure-cookie.
        return self.public_url.startswith("https://")

    @property
    def sqlalchemy_url(self) -> str:
        """URL для SQLAlchemy: драйвер psycopg 3 явно, иначе SA выберет psycopg2."""
        _, rest = self.database_url.split("://", 1)
        return f"postgresql+psycopg://{rest}"

    @property
    def conninfo(self) -> str:
        """URL для libpq (procrastinate, psql): без суффикса драйвера SQLAlchemy."""
        _, rest = self.database_url.split("://", 1)
        return f"postgresql://{rest}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
