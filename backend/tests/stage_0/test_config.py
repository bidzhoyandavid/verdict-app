from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from verdict.config import Settings

pytestmark = pytest.mark.stage_0


def make(**overrides: object) -> Settings:
    # _env_file=None: тест не зависит от .env разработчика.
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_prod_rejects_placeholder_secrets() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY, ENCRYPTION_KEYS"):
        make(app_env="prod", secret_key="change-me", encryption_keys="")


def test_prod_accepts_real_secrets() -> None:
    settings = make(app_env="prod", secret_key="s" * 40, encryption_keys="k" * 44)

    assert settings.app_env == "prod"


def test_dev_allows_placeholders() -> None:
    assert make(app_env="dev").secret_key.get_secret_value() == "change-me"


def test_only_postgres_database() -> None:
    with pytest.raises(ValidationError, match="PostgreSQL"):
        make(database_url="sqlite:///./verdict.db")


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@h:5432/db",
        "postgres://u:p@h:5432/db",
        "postgresql+psycopg://u:p@h:5432/db",
    ],
)
def test_driver_urls(url: str) -> None:
    settings = make(database_url=url)

    assert settings.sqlalchemy_url == "postgresql+psycopg://u:p@h:5432/db"
    assert settings.conninfo == "postgresql://u:p@h:5432/db"


def test_env_file_with_inline_comments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Формат .env: значение, пробелы, комментарий.
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("DEFAULT_LOCALE", raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "DEPLOYMENT_MODE=self_hosted      # cloud | self_hosted\nDEFAULT_LOCALE=en  # ru | en\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env)

    assert settings.deployment_mode == "self_hosted"
    assert settings.default_locale == "en"


def test_secrets_not_in_repr() -> None:
    settings = make(secret_key="super-secret-value", llm_api_key="sk-live-123456789")

    assert "super-secret-value" not in repr(settings)
    assert "sk-live-123456789" not in repr(settings)
