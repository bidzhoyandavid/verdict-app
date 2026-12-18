"""Запуск, изменение плана и остановка (этап 6, шаг 1; L1, N15, правило 15.3).

`test.approved_version_id` — действующая версия плана. Последняя по номеру ею
быть не обязана: после одобрения появляются просьбы об изменении, и отклонённая
просьба тоже остаётся версией. Для уже одобренных тестов берётся версия
последнего одобрения.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "company",
        sa.Column("timezone", sa.String(64), server_default="Europe/Moscow", nullable=False),
    )
    op.add_column("test", sa.Column("approved_version_id", sa.Uuid(), nullable=True))
    op.add_column("test", sa.Column("started_on", sa.Date(), nullable=True))
    op.add_column("test", sa.Column("planned_stop", sa.Date(), nullable=True))
    op.add_column("test", sa.Column("stop_reason", sa.String(20), nullable=True))
    op.add_column("test", sa.Column("stop_details", sa.Text(), server_default="", nullable=False))
    op.create_foreign_key(
        "fk_test_approved_version",
        "test",
        "test_plan_version",
        ["approved_version_id", "id", "company_id"],
        ["id", "test_id", "company_id"],
    )
    op.execute(
        "UPDATE test SET approved_version_id = ("
        "SELECT plan_version_id FROM approval WHERE approval.test_id = test.id "
        "AND kind = 'design' AND decision = 'approved' ORDER BY created_at DESC LIMIT 1) "
        "WHERE status NOT IN ('backlog', 'design', 'design_review', 'design_returned')"
    )
    op.create_check_constraint(
        op.f("ck_test_stop_reason"),
        "test",
        "stop_reason IN ('harm', 'not_needed', 'already_visible')",
    )
    op.create_check_constraint(
        op.f("ck_test_early_stop_explained"),
        "test",
        "(stop_reason IS NULL AND status <> 'stopped_early') "
        "OR (stop_reason IS NOT NULL AND stop_details <> '')",
    )
    op.create_table(
        "plan_change",
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("base_version_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("overdue_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'returned', 'withdrawn', 'cancelled')",
            name=op.f("ck_plan_change_status"),
        ),
        sa.CheckConstraint("reason <> ''", name=op.f("ck_plan_change_has_reason")),
        sa.CheckConstraint(
            "(status = 'pending') = (closed_at IS NULL)", name=op.f("ck_plan_change_closed")
        ),
        sa.ForeignKeyConstraint(
            ["base_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_plan_change_base_version",
        ),
        sa.ForeignKeyConstraint(
            ["version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_plan_change_version",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_plan_change_requested_by",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plan_change")),
    )
    op.create_index("ix_plan_change_test", "plan_change", ["test_id", "created_at"])
    op.create_index(
        "uq_plan_change_pending",
        "plan_change",
        ["test_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_table("plan_change")
    op.drop_constraint(op.f("ck_test_early_stop_explained"), "test", type_="check")
    op.drop_constraint(op.f("ck_test_stop_reason"), "test", type_="check")
    op.drop_constraint("fk_test_approved_version", "test", type_="foreignkey")
    for column in ("stop_details", "stop_reason", "planned_stop", "started_on"):
        op.drop_column("test", column)
    op.drop_column("test", "approved_version_id")
    op.drop_column("company", "timezone")
