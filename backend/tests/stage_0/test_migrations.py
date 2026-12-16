"""17.1 п.4: миграции с нуля до последней и обратно; модели совпадают со схемой."""

from __future__ import annotations

from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from tests.conftest import alembic_config, drop_database, recreate_database
from verdict.config import Settings
from verdict.models import Base

pytestmark = pytest.mark.stage_0


@pytest.fixture
def scratch_db(settings: Settings) -> Iterator[str]:
    # Отдельная база: откат до нуля не должен задевать общую тестовую.
    url = settings.conninfo.rsplit("/", 1)[0] + "/verdict_test_migrations"
    recreate_database(url)
    yield url
    drop_database(url)


def user_objects(url: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            r"""
            SELECT 'rel:' || relname FROM pg_class
            WHERE relnamespace = 'public'::regnamespace AND relname NOT LIKE 'alembic\_version%'
            UNION ALL
            SELECT 'fn:' || proname FROM pg_proc WHERE pronamespace = 'public'::regnamespace
            UNION ALL
            SELECT 'type:' || typname FROM pg_type
            WHERE typnamespace = 'public'::regnamespace AND typtype IN ('e', 'c')
                AND typrelid = 0
            """
        ).fetchall()
    return {row[0] for row in rows}


def test_upgrade_downgrade_upgrade(scratch_db: str) -> None:
    config = alembic_config(scratch_db)

    command.upgrade(config, "head")
    after_first_upgrade = user_objects(scratch_db)
    command.downgrade(config, "base")
    after_downgrade = user_objects(scratch_db)
    command.upgrade(config, "head")

    assert after_downgrade == set(), f"остались объекты после отката: {after_downgrade}"
    assert user_objects(scratch_db) == after_first_upgrade


def test_each_step_down_and_up(scratch_db: str) -> None:
    """Откат на одну миграцию назад и обратно с каждой ступени."""
    config = alembic_config(scratch_db)
    command.upgrade(config, "head")

    from alembic.script import ScriptDirectory

    revisions = list(ScriptDirectory.from_config(config).walk_revisions())
    for _ in revisions:
        command.downgrade(config, "-1")
    for _ in revisions:
        command.upgrade(config, "+1")
        command.downgrade(config, "-1")
        command.upgrade(config, "+1")


def test_models_match_migrations(migrated_db: str, settings: Settings) -> None:
    engine = create_engine(settings.sqlalchemy_url)
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={
                "include_object": lambda obj, name, *_: (
                    not (name or "").startswith("procrastinate_")
                ),
                "compare_type": True,
            },
        )
        diff = compare_metadata(context, Base.metadata)
    engine.dispose()

    assert diff == [], f"модели расходятся с миграциями, нужна новая миграция: {diff}"
