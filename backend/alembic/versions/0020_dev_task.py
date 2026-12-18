"""Задача на разработку (этап 6, шаг 4; S16, N9).

Параметров эксперимента в таблице нет намеренно: их берут из действующего плана.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'invite', 'password_reset', 'member_joined', "
    "'design_review_requested', 'design_review_taken', 'design_review_overdue', "
    "'design_returned', 'design_approved', 'design_plan_changed', "
    "'plan_change_requested', 'plan_change_approved', 'plan_change_returned', "
    "'plan_change_overdue', 'analysis_due', 'stopped_early'"
)


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_notification_kind"), "notification", type_="check")
    op.create_check_constraint(op.f("ck_notification_kind"), "notification", f"kind IN ({kinds})")


def upgrade() -> None:
    op.create_table(
        "dev_task",
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("plan_version_id", sa.Uuid(), nullable=False),
        sa.Column("flag_key", sa.String(100), server_default="", nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column("logging", sa.Text(), server_default="", nullable=False),
        sa.Column("acceptance", sa.Text(), server_default="", nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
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
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_dev_task_plan_version",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_dev_task_updated_by",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dev_task")),
        sa.UniqueConstraint("test_id", name="uq_dev_task_test"),
    )
    _set_kinds(f"{KINDS}, 'dev_task_edited'")


def downgrade() -> None:
    op.execute("DELETE FROM notification WHERE kind = 'dev_task_edited'")
    _set_kinds(KINDS)
    op.drop_table("dev_task")
