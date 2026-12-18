"""Проверка дизайна: закрепление и решения аналитика (этап 5, шаг 1).

Раздел 14: `Approval` → Test, TestPlanVersion, User. Решение — подпись под
конкретной версией плана, поэтому база держит три вещи сама, а не надеется на
сервис: версия принадлежит этому же тесту (составной внешний ключ), автор не
подписывает свой тест (правило 15.4), подпись не правят и не стирают.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOT_AUTHOR_FUNCTION = """
CREATE OR REPLACE FUNCTION approval_not_author() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM test WHERE id = NEW.test_id AND author_id = NEW.reviewer_id
    ) THEN
        RAISE EXCEPTION 'the author cannot review their own test';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

FROZEN_FUNCTION = """
CREATE OR REPLACE FUNCTION approval_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'approval is append-only';
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column("test", sa.Column("review_taken_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("test", sa.Column("review_comment", sa.Text(), server_default="", nullable=False))
    op.create_check_constraint(
        op.f("ck_test_taken_by_someone"),
        "test",
        "review_taken_at IS NULL OR reviewer_id IS NOT NULL",
    )
    op.create_unique_constraint(
        "uq_test_plan_version_id_test_company",
        "test_plan_version",
        ["id", "test_id", "company_id"],
    )
    op.create_table(
        "approval",
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("plan_version_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("comment", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "field_refs",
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
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('design', 'conclusion', 'plan_change')", name=op.f("ck_approval_kind")
        ),
        sa.CheckConstraint(
            "decision IN ('approved', 'returned')", name=op.f("ck_approval_decision")
        ),
        sa.CheckConstraint(
            "decision = 'approved' OR comment <> ''", name=op.f("ck_approval_return_has_comment")
        ),
        sa.ForeignKeyConstraint(
            ["plan_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_approval_plan_version",
        ),
        sa.ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_approval_test"
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_approval_reviewer",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval")),
    )
    op.create_index("ix_approval_test_created", "approval", ["test_id", "created_at"])
    op.execute(NOT_AUTHOR_FUNCTION)
    op.execute(
        "CREATE TRIGGER approval_not_author BEFORE INSERT ON approval "
        "FOR EACH ROW EXECUTE FUNCTION approval_not_author()"
    )
    op.execute(FROZEN_FUNCTION)
    op.execute(
        "CREATE TRIGGER approval_frozen BEFORE UPDATE OR DELETE ON approval "
        "FOR EACH ROW EXECUTE FUNCTION approval_frozen()"
    )


def downgrade() -> None:
    op.drop_table("approval")
    op.execute("DROP FUNCTION IF EXISTS approval_frozen()")
    op.execute("DROP FUNCTION IF EXISTS approval_not_author()")
    op.drop_constraint("uq_test_plan_version_id_test_company", "test_plan_version", type_="unique")
    op.drop_constraint(op.f("ck_test_taken_by_someone"), "test", type_="check")
    op.drop_column("test", "review_comment")
    op.drop_column("test", "review_taken_at")
