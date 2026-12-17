"""Каталог метрик и библиотека примеров запросов (этап 3, шаг 1; S4, S5).

Версии append-only: правку SQL, диалекта и номера запрещает триггер, а не
только сервис — на проверенную версию ссылаются одобренные планы тестов
(правило 15.2, раздел 14).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Один триггер на обе таблицы версий: менять можно только подпись аналитика.
FROZEN_FUNCTION = """
CREATE OR REPLACE FUNCTION catalog_version_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.sql IS DISTINCT FROM OLD.sql
        OR NEW.dialect IS DISTINCT FROM OLD.dialect
        OR NEW.number IS DISTINCT FROM OLD.number
    THEN
        RAISE EXCEPTION 'catalog version is append-only: create a new version';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.create_table(
        "metric",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "aliases", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("definition", sa.Text(), server_default="", nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("metric_type", sa.String(length=20), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("unit IN ('user', 'session', 'order', 'other')", name="ck_metric_unit"),
        sa.CheckConstraint(
            "metric_type IN ('proportion', 'mean', 'ratio')", name="ck_metric_metric_type"
        ),
        sa.CheckConstraint("direction IN ('up', 'down')", name="ck_metric_direction"),
        sa.CheckConstraint("status IN ('proposed', 'active', 'archived')", name="ck_metric_status"),
        sa.CheckConstraint(
            "status <> 'archived' OR archived_at IS NOT NULL",
            name="ck_metric_archived_without_date",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name="fk_metric_company_id_company"
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_metric_created_by",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_metric"),
        sa.UniqueConstraint("id", "company_id", name="uq_metric_id_company"),
    )
    op.create_index("ix_metric_company", "metric", ["company_id"])
    op.create_index(
        "uq_metric_company_name_lower",
        "metric",
        ["company_id", sa.text("lower(name)")],
        unique=True,
    )

    op.create_table(
        "metric_version",
        sa.Column("metric_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("dialect", sa.String(length=20), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column(
            "params", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("verified_by", sa.Uuid(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("number >= 1", name="ck_metric_version_number_positive"),
        sa.CheckConstraint(
            "(verified_by IS NULL) = (verified_at IS NULL)",
            name="ck_metric_version_verified_both_or_none",
        ),
        sa.ForeignKeyConstraint(
            ["metric_id", "company_id"],
            ["metric.id", "metric.company_id"],
            name="fk_metric_version_metric",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_metric_version_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_metric_version_verified_by",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_metric_version"),
        sa.UniqueConstraint("metric_id", "number", name="uq_metric_version_metric_number"),
        sa.UniqueConstraint("id", "company_id", name="uq_metric_version_id_company"),
    )
    op.create_index("ix_metric_version_metric", "metric_version", ["metric_id"])

    op.create_table(
        "query_example",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "origin", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('proposed', 'active', 'archived')", name="ck_query_example_status"
        ),
        sa.CheckConstraint(
            "status <> 'archived' OR archived_at IS NOT NULL",
            name="ck_query_example_archived_without_date",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name="fk_query_example_company_id_company"
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_query_example_connection",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_example_created_by",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_query_example"),
        sa.UniqueConstraint("id", "company_id", name="uq_query_example_id_company"),
    )
    op.create_index("ix_query_example_company", "query_example", ["company_id"])
    op.create_index(
        "uq_query_example_company_title_lower",
        "query_example",
        ["company_id", sa.text("lower(title)")],
        unique=True,
    )

    op.create_table(
        "query_example_version",
        sa.Column("example_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("when_to_use", sa.Text(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("dialect", sa.String(length=20), nullable=False),
        sa.Column(
            "tables", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "params", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("verified_by", sa.Uuid(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("number >= 1", name="ck_query_example_version_number_positive"),
        sa.CheckConstraint(
            "(verified_by IS NULL) = (verified_at IS NULL)",
            name="ck_query_example_version_verified_both_or_none",
        ),
        sa.ForeignKeyConstraint(
            ["example_id", "company_id"],
            ["query_example.id", "query_example.company_id"],
            name="fk_query_example_version_example",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_example_version_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_example_version_verified_by",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_query_example_version"),
        sa.UniqueConstraint("example_id", "number", name="uq_query_example_version_example_number"),
        sa.UniqueConstraint("id", "company_id", name="uq_query_example_version_id_company"),
    )
    op.create_index("ix_query_example_version_example", "query_example_version", ["example_id"])

    op.execute(FROZEN_FUNCTION)
    for table in ("metric_version", "query_example_version"):
        op.execute(
            f"CREATE TRIGGER {table}_frozen BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION catalog_version_frozen()"
        )


def downgrade() -> None:
    for table in ("query_example_version", "metric_version"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_frozen ON {table}")
    op.execute("DROP FUNCTION IF EXISTS catalog_version_frozen()")
    op.drop_index("ix_query_example_version_example", table_name="query_example_version")
    op.drop_table("query_example_version")
    op.drop_index("uq_query_example_company_title_lower", table_name="query_example")
    op.drop_index("ix_query_example_company", table_name="query_example")
    op.drop_table("query_example")
    op.drop_index("ix_metric_version_metric", table_name="metric_version")
    op.drop_table("metric_version")
    op.drop_index("uq_metric_company_name_lower", table_name="metric")
    op.drop_index("ix_metric_company", table_name="metric")
    op.drop_table("metric")
