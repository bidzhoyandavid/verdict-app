"""Прогон анализа, файлы-источники и лимит строк анализа (этап 7, шаг 4).

- `dataset`: загруженный CSV/Parquet теста — описание и сопоставление колонок;
  сам файл лежит в хранилище файлов.
- `analysis_run`: расчёт теста по версии плана — источник, отклонения и кто их
  подтвердил, шаги, вопросы, результат. Живой прогон у теста один.
- `warehouse_limit.max_analysis_rows`: анализ забирает строку на единицу, и
  потолок строк у него свой.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE = "'draft', 'awaiting_confirmation', 'queued', 'running', 'waiting_answer'"
STATUSES = f"{ACTIVE}, 'done', 'failed', 'cancelled'"


def upgrade() -> None:
    op.add_column(
        "warehouse_limit",
        sa.Column("max_analysis_rows", sa.Integer(), server_default="2000000", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_warehouse_limit_analysis_rows_range"),
        "warehouse_limit",
        "max_analysis_rows BETWEEN 1 AND 20000000",
    )

    op.create_table(
        "dataset",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("file_format", sa.String(10), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("columns", JSONB(), nullable=False),
        sa.Column("column_map", JSONB(), server_default="{}", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "file_format IN ('csv', 'parquet')", name=op.f("ck_dataset_file_format")
        ),
        sa.CheckConstraint("size_bytes >= 0 AND rows >= 0", name=op.f("ck_dataset_sizes_positive")),
        sa.ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_dataset_test"
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_dataset_created_by",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset")),
        sa.UniqueConstraint("id", "test_id", "company_id", name="uq_dataset_id_test_company"),
    )
    op.create_index("ix_dataset_test_created", "dataset", ["test_id", "created_at"])

    op.create_table(
        "analysis_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("plan_version_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("deviations", JSONB(), server_default="[]", nullable=False),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("steps", JSONB(), server_default="[]", nullable=False),
        sa.Column("questions", JSONB(), server_default="[]", nullable=False),
        sa.Column("queries", JSONB(), server_default="[]", nullable=False),
        sa.Column("results", JSONB(), server_default="{}", nullable=False),
        sa.Column("error_code", sa.String(64), server_default="", nullable=False),
        sa.Column("error_detail", sa.Text(), server_default="", nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("source IN ('warehouse', 'file')", name=op.f("ck_analysis_run_source")),
        sa.CheckConstraint(f"status IN ({STATUSES})", name=op.f("ck_analysis_run_status")),
        sa.CheckConstraint(
            "(source = 'file') = (dataset_id IS NOT NULL)",
            name=op.f("ck_analysis_run_file_has_dataset"),
        ),
        sa.CheckConstraint(
            "(confirmed_by IS NULL) = (confirmed_at IS NULL)",
            name=op.f("ck_analysis_run_confirmed_pair"),
        ),
        sa.ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_analysis_run_test"
        ),
        sa.ForeignKeyConstraint(
            ["plan_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_analysis_run_plan_version",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id", "test_id", "company_id"],
            ["dataset.id", "dataset.test_id", "dataset.company_id"],
            name="fk_analysis_run_dataset",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_analysis_run_confirmed_by",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_analysis_run_created_by",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_run")),
    )
    op.create_index("ix_analysis_run_test_created", "analysis_run", ["test_id", "created_at"])
    op.create_index(
        "uq_analysis_run_active",
        "analysis_run",
        ["test_id"],
        unique=True,
        postgresql_where=sa.text(f"status IN ({ACTIVE})"),
    )


def downgrade() -> None:
    op.drop_index("uq_analysis_run_active", table_name="analysis_run")
    op.drop_index("ix_analysis_run_test_created", table_name="analysis_run")
    op.drop_table("analysis_run")
    op.drop_index("ix_dataset_test_created", table_name="dataset")
    op.drop_table("dataset")
    op.drop_constraint(
        op.f("ck_warehouse_limit_analysis_rows_range"), "warehouse_limit", type_="check"
    )
    op.drop_column("warehouse_limit", "max_analysis_rows")
