"""Тест, версии его плана и переписка с ассистентом (этап 4, шаг 1).

Раздел 14: `Test` → `TestPlanVersion`, `Message`. Версия плана — документ, под
которым подписывается аналитик (этап 5), поэтому замороженную версию не меняют
ни сервис, ни запрос в обход: это запрещает триггер `test_plan_frozen`, как у
версий каталога на этапе 3.

Изоляция компаний держится составными внешними ключами `(id, company_id)`:
тест чужой команды, метрика чужой компании и сообщение чужого теста невозможны
на уровне базы, а не только в коде.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


FROZEN_FUNCTION = """
CREATE OR REPLACE FUNCTION test_plan_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.frozen_at IS NOT NULL
        AND (NEW.plan IS DISTINCT FROM OLD.plan
            OR NEW.estimate IS DISTINCT FROM OLD.estimate
            OR NEW.answers IS DISTINCT FROM OLD.answers
            OR NEW.number IS DISTINCT FROM OLD.number
            OR NEW.metric_version_id IS DISTINCT FROM OLD.metric_version_id)
    THEN
        RAISE EXCEPTION 'frozen test plan version is read-only: create a new version';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "test",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("change", sa.Text(), server_default="", nullable=False),
        sa.Column("hypothesis", sa.Text(), server_default="", nullable=False),
        sa.Column("audience", sa.Text(), server_default="", nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("planned_start", sa.Date(), nullable=True),
        sa.Column("primary_metric_id", sa.Uuid(), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "platform IN ('web', 'ios', 'android', 'backend', 'other')",
            name=op.f("ck_test_platform"),
        ),
        sa.CheckConstraint(
            "status IN ('backlog', 'design', 'design_returned', 'design_review', "
            "'approved', 'running', 'stopped_early', 'analysis_due', 'analysis', "
            "'conclusion_review', 'conclusion_returned', 'concluded', 'decided')",
            name=op.f("ck_test_status"),
        ),
        sa.ForeignKeyConstraint(
            ["author_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_author",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f("fk_test_company_id_company")
        ),
        sa.ForeignKeyConstraint(
            ["primary_metric_id", "company_id"],
            ["metric.id", "metric.company_id"],
            name="fk_test_primary_metric",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_reviewer",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["team_id", "company_id"], ["team.id", "team.company_id"], name="fk_test_team"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_test")),
        sa.UniqueConstraint("id", "company_id", name="uq_test_id_company"),
    )
    # Название уникально среди живых тестов: удалённый не мешает занять имя.
    op.execute(
        "CREATE UNIQUE INDEX uq_test_company_name_lower ON test (company_id, lower(name)) "
        "WHERE deleted_at IS NULL"
    )
    op.create_index("ix_test_company_status", "test", ["company_id", "status"], unique=False)
    op.create_index("ix_test_team", "test", ["team_id"], unique=False)
    op.create_table(
        "message",
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("text", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "context", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(role = 'user') = (author_id IS NOT NULL)",
            name=op.f("ck_message_author_only_for_user"),
        ),
        sa.CheckConstraint("role IN ('user', 'assistant', 'tool')", name=op.f("ck_message_role")),
        sa.ForeignKeyConstraint(
            ["author_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_message_author",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["test_id", "company_id"],
            ["test.id", "test.company_id"],
            name="fk_message_test",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message")),
        sa.UniqueConstraint("id", "company_id", name="uq_message_id_company"),
    )
    op.create_index("ix_message_test_created", "message", ["test_id", "created_at"], unique=False)
    op.create_table(
        "test_plan_version",
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column(
            "plan", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "estimate", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "answers", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("metric_version_id", sa.Uuid(), nullable=True),
        sa.Column("example_version_id", sa.Uuid(), nullable=True),
        sa.Column("baseline_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("number >= 1", name=op.f("ck_test_plan_version_number_positive")),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_plan_version_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["example_version_id", "company_id"],
            ["query_example_version.id", "query_example_version.company_id"],
            name="fk_test_plan_version_example_version",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["metric_version_id", "company_id"],
            ["metric_version.id", "metric_version.company_id"],
            name="fk_test_plan_version_metric_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["test_id", "company_id"],
            ["test.id", "test.company_id"],
            name="fk_test_plan_version_test",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_test_plan_version")),
        sa.UniqueConstraint("id", "company_id", name="uq_test_plan_version_id_company"),
        sa.UniqueConstraint("test_id", "number", name="uq_test_plan_version_test_number"),
    )
    op.create_index("ix_test_plan_version_test", "test_plan_version", ["test_id"], unique=False)
    op.execute(FROZEN_FUNCTION)
    op.execute(
        "CREATE TRIGGER test_plan_frozen BEFORE UPDATE ON test_plan_version "
        "FOR EACH ROW EXECUTE FUNCTION test_plan_frozen()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS test_plan_frozen ON test_plan_version")
    op.execute("DROP FUNCTION IF EXISTS test_plan_frozen()")
    op.drop_index("ix_test_plan_version_test", table_name="test_plan_version")
    op.drop_table("test_plan_version")
    op.drop_index("ix_message_test_created", table_name="message")
    op.drop_table("message")
    op.drop_index("ix_test_team", table_name="test")
    op.drop_index("ix_test_company_status", table_name="test")
    op.drop_index("uq_test_company_name_lower", table_name="test")
    op.drop_table("test")
