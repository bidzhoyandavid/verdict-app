"""Компания, участники, команды, одобряющие (этап 1, ADR-0001).

Участники и одобряющие команды ссылаются составным ключом (id, company_id):
база не примет связь команды с пользователем другой компании.
Журналы audit_log и llm_call получают внешние ключи на компанию и автора,
обещанные на этапе 0.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company",
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "context", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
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
        sa.CheckConstraint("status IN ('active', 'disabled')", name=op.f("ck_company_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_company")),
    )
    op.create_index(
        "uq_company_name_lower", "company", [sa.literal_column("lower(name)")], unique=True
    )
    op.create_table(
        "team",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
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
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f("fk_team_company_id_company")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team")),
        sa.UniqueConstraint("id", "company_id", name="uq_team_id_company"),
    )
    op.create_index(
        "uq_team_company_name_lower",
        "team",
        ["company_id", sa.literal_column("lower(name)")],
        unique=True,
    )
    op.create_table(
        "users",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(length=200), server_default="", nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("locale", sa.String(length=2), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("locale IN ('ru', 'en')", name=op.f("ck_users_locale")),
        sa.CheckConstraint("role IN ('owner', 'analyst', 'product')", name=op.f("ck_users_role")),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'disabled')", name=op.f("ck_users_status")
        ),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lower")),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f("fk_users_company_id_company")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("id", "company_id", name="uq_users_id_company"),
    )
    op.create_index("ix_users_company", "users", ["company_id"], unique=False)
    op.create_table(
        "team_approver",
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["team_id", "company_id"],
            ["team.id", "team.company_id"],
            name="fk_team_approver_team",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_team_approver_user",
        ),
        sa.PrimaryKeyConstraint("team_id", "user_id", name=op.f("pk_team_approver")),
    )
    op.create_index("ix_team_approver_user", "team_approver", ["user_id"], unique=False)
    op.create_table(
        "team_member",
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["team_id", "company_id"],
            ["team.id", "team.company_id"],
            name="fk_team_member_team",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "company_id"], ["users.id", "users.company_id"], name="fk_team_member_user"
        ),
        sa.PrimaryKeyConstraint("team_id", "user_id", name=op.f("pk_team_member")),
    )
    op.create_index("ix_team_member_user", "team_member", ["user_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_audit_log_company_id_company"), "audit_log", "company", ["company_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("fk_audit_log_actor_id_users"), "audit_log", "users", ["actor_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("fk_llm_call_company_id_company"), "llm_call", "company", ["company_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_llm_call_company_id_company"), "llm_call", type_="foreignkey")
    op.drop_constraint(op.f("fk_audit_log_actor_id_users"), "audit_log", type_="foreignkey")
    op.drop_constraint(op.f("fk_audit_log_company_id_company"), "audit_log", type_="foreignkey")
    op.drop_index("ix_team_member_user", table_name="team_member")
    op.drop_table("team_member")
    op.drop_index("ix_team_approver_user", table_name="team_approver")
    op.drop_table("team_approver")
    op.drop_index("ix_users_company", table_name="users")
    op.drop_table("users")
    op.drop_index("uq_team_company_name_lower", table_name="team")
    op.drop_table("team")
    op.drop_index("uq_company_name_lower", table_name="company")
    op.drop_table("company")
