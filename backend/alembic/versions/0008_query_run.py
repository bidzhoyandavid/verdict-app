"""Журнал запросов к хранилищу клиента (этап 2, шаг 5; правило 15.1).

Пишется на каждый запрос, включая отклонённые: кто запустил, кто подтвердил
дорогой запрос, оценка до выполнения и факт после. Строк данных здесь нет —
только их число и время. Плюс лимит компании на прочитанные строки.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "query_run",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estimate_rows", sa.BigInteger(), nullable=True),
        sa.Column("estimate_bytes", sa.BigInteger(), nullable=True),
        sa.Column("estimate_cost", sa.Float(), nullable=True),
        sa.Column(
            "estimate_details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("over_limit", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("result_rows", sa.Integer(), nullable=True),
        sa.Column("result_truncated", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("elapsed_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=60), server_default="", nullable=False),
        sa.Column("error_detail", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "source IN ('connection_check', 'metric_check', 'assistant', 'analysis')",
            name=op.f("ck_query_run_source"),
        ),
        sa.CheckConstraint(
            "status IN ('estimated', 'needs_confirmation', 'confirmed', 'running',"
            " 'done', 'failed', 'refused')",
            name=op.f("ck_query_run_status"),
        ),
        sa.CheckConstraint(
            "(confirmed_by IS NULL) = (confirmed_at IS NULL)",
            name=op.f("ck_query_run_confirmed_both_or_none"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_run_actor",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f("fk_query_run_company_id_company")
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_query_run_confirmed_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_query_run_connection",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_query_run")),
    )
    op.create_index(
        "ix_query_run_company_created", "query_run", ["company_id", "created_at"], unique=False
    )
    op.add_column(
        "warehouse_limit",
        sa.Column("max_scanned_rows", sa.BigInteger(), server_default="50000000", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("warehouse_limit", "max_scanned_rows")
    op.drop_index("ix_query_run_company_created", table_name="query_run")
    op.drop_table("query_run")
