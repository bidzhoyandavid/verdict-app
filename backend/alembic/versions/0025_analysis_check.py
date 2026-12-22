"""Прогон-проверка по просьбе в чате отчёта (этап 8, шаг 3).

Проверка — тот же прогон анализа с вариацией из закрытого списка: своя
строка `analysis_run` с `purpose = 'check'` и ссылкой на проверяемый анализ.
Ссылка составная, с тестом и компанией: проверка не сошлётся на чужой прогон.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analysis_run",
        sa.Column("purpose", sa.String(length=20), server_default="analysis", nullable=False),
    )
    op.add_column("analysis_run", sa.Column("parent_run_id", sa.Uuid(), nullable=True))
    op.add_column(
        "analysis_run", sa.Column("request", sa.Text(), server_default="", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_analysis_run_purpose"), "analysis_run", "purpose IN ('analysis', 'check')"
    )
    op.create_check_constraint(
        op.f("ck_analysis_run_check_has_parent"),
        "analysis_run",
        "(purpose = 'check') = (parent_run_id IS NOT NULL)",
    )
    op.create_unique_constraint(
        "uq_analysis_run_id_test_company", "analysis_run", ["id", "test_id", "company_id"]
    )
    op.create_foreign_key(
        "fk_analysis_run_parent",
        "analysis_run",
        "analysis_run",
        ["parent_run_id", "test_id", "company_id"],
        ["id", "test_id", "company_id"],
    )


def downgrade() -> None:
    # Проверки без своей колонки неотличимы от анализа: прежний код счёл бы их выводом.
    op.execute("DELETE FROM analysis_run WHERE purpose = 'check'")
    op.drop_constraint("fk_analysis_run_parent", "analysis_run", type_="foreignkey")
    op.drop_constraint("uq_analysis_run_id_test_company", "analysis_run", type_="unique")
    op.drop_constraint(op.f("ck_analysis_run_check_has_parent"), "analysis_run", type_="check")
    op.drop_constraint(op.f("ck_analysis_run_purpose"), "analysis_run", type_="check")
    op.drop_column("analysis_run", "request")
    op.drop_column("analysis_run", "parent_run_id")
    op.drop_column("analysis_run", "purpose")
