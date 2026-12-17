"""Подключения к хранилищам клиента (этап 2, шаг 1; tech-spec 4).

Три таблицы: подключение с зашифрованным секретом, видимые таблицы подключения
и лимиты компании на один запрос (правило 15.1). Секрет — только в
`secret_encrypted`, зашифрованный Fernet; отзыв доступа стирает его.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "warehouse_limit",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), server_default="30", nullable=False),
        sa.Column("max_result_rows", sa.Integer(), server_default="10000", nullable=False),
        sa.Column(
            "max_scanned_bytes", sa.BigInteger(), server_default="21474836480", nullable=False
        ),
        sa.Column("max_check_bytes", sa.BigInteger(), server_default="2147483648", nullable=False),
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
            "max_check_bytes > 0", name=op.f("ck_warehouse_limit_check_bytes_positive")
        ),
        sa.CheckConstraint(
            "max_result_rows BETWEEN 1 AND 1000000", name=op.f("ck_warehouse_limit_rows_range")
        ),
        sa.CheckConstraint(
            "max_scanned_bytes > 0", name=op.f("ck_warehouse_limit_scanned_bytes_positive")
        ),
        sa.CheckConstraint(
            "timeout_seconds BETWEEN 1 AND 3600", name=op.f("ck_warehouse_limit_timeout_range")
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f("fk_warehouse_limit_company_id_company")
        ),
        sa.PrimaryKeyConstraint("company_id", name=op.f("pk_warehouse_limit")),
    )
    op.create_table(
        "warehouse_connection",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("driver", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("host", sa.String(length=255), server_default="", nullable=False),
        sa.Column("port", sa.Integer(), nullable=True),
        sa.Column("database", sa.String(length=200), server_default="", nullable=False),
        sa.Column("username", sa.String(length=200), server_default="", nullable=False),
        sa.Column("secret_encrypted", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "options", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("test_ok", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "test_report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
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
            "driver IN ('postgres', 'clickhouse', 'bigquery')",
            name=op.f("ck_warehouse_connection_driver"),
        ),
        sa.CheckConstraint(
            "status <> 'revoked' OR (secret_encrypted = '' AND revoked_at IS NOT NULL)",
            name=op.f("ck_warehouse_connection_revoked_without_secret"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name=op.f("ck_warehouse_connection_status")
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f("fk_warehouse_connection_company_id_company")
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_warehouse_connection_created_by",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_warehouse_connection")),
        sa.UniqueConstraint("id", "company_id", name="uq_warehouse_connection_id_company"),
    )
    op.create_index(
        "ix_warehouse_connection_company", "warehouse_connection", ["company_id"], unique=False
    )
    op.create_index(
        "uq_warehouse_connection_company_name_lower",
        "warehouse_connection",
        ["company_id", sa.literal_column("lower(name)")],
        unique=True,
    )
    op.create_table(
        "warehouse_visible_table",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("schema_name", sa.String(length=200), nullable=False),
        sa.Column("table_name", sa.String(length=200), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column(
            "excluded_columns",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["connection_id", "company_id"],
            ["warehouse_connection.id", "warehouse_connection.company_id"],
            name="fk_warehouse_visible_table_connection",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "connection_id", "schema_name", "table_name", name=op.f("pk_warehouse_visible_table")
        ),
    )
    op.create_index(
        "ix_warehouse_visible_table_company",
        "warehouse_visible_table",
        ["company_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_warehouse_visible_table_company", table_name="warehouse_visible_table")
    op.drop_table("warehouse_visible_table")
    op.drop_index("uq_warehouse_connection_company_name_lower", table_name="warehouse_connection")
    op.drop_index("ix_warehouse_connection_company", table_name="warehouse_connection")
    op.drop_table("warehouse_connection")
    op.drop_table("warehouse_limit")
