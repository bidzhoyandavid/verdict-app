"""Запуски «Теста подключения» (этап 2, шаг 6; S3).

Введённое на экране до сохранения подключения: секрет зашифрован, в хранилище
ходит воркер. В report — итог теста и каталог таблиц с колонками.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "warehouse_connection_check",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("driver", sa.String(length=20), nullable=False),
        sa.Column("host", sa.String(length=255), server_default="", nullable=False),
        sa.Column("port", sa.Integer(), nullable=True),
        sa.Column("database", sa.String(length=200), server_default="", nullable=False),
        sa.Column("username", sa.String(length=200), server_default="", nullable=False),
        sa.Column("secret_encrypted", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "options", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "report", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "driver IN ('postgres', 'clickhouse', 'bigquery')",
            name=op.f("ck_warehouse_connection_check_driver"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'failed')",
            name=op.f("ck_warehouse_connection_check_status"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_warehouse_connection_check_actor",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["company.id"],
            name=op.f("fk_warehouse_connection_check_company_id_company"),
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_warehouse_connection_check_connection",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_warehouse_connection_check")),
        sa.UniqueConstraint("id", "company_id", name="uq_warehouse_connection_check_id_company"),
    )
    op.create_index(
        "ix_warehouse_connection_check_company",
        "warehouse_connection_check",
        ["company_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_warehouse_connection_check_company", table_name="warehouse_connection_check")
    op.drop_table("warehouse_connection_check")
