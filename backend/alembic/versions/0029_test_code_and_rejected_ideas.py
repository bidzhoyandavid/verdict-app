"""Номера тестов (GR-001) и отклонённые идеи бэклога.

Решение основателя 2026-12-23: у команды есть сокращение, у теста — номер
внутри него. Номер получает тест, а не идея: он выдаётся при переходе в дизайн
и больше не меняется. Идею можно отклонить с причиной — она остаётся в бэклоге.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Функция чистая (имя → буквы) и покрыта тестом; копия здесь разошлась бы с ней.
from verdict.modules.org import team_key

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("team", sa.Column("key", sa.String(5), nullable=True))
    connection = op.get_bind()
    taken: dict[object, set[str]] = {}
    teams = connection.execute(
        sa.text("SELECT id, company_id, name FROM team ORDER BY created_at, id")
    ).all()
    for team_id, company_id, name in teams:
        used = taken.setdefault(company_id, set())
        key = team_key.suggest(name, used)
        used.add(key)
        connection.execute(
            sa.text("UPDATE team SET key = :key WHERE id = :id"), {"key": key, "id": team_id}
        )
    op.alter_column("team", "key", nullable=False)
    op.create_check_constraint(op.f("ck_team_key"), "team", f"key ~ '{team_key.KEY_PATTERN}'")
    op.create_unique_constraint("uq_team_company_key", "team", ["company_id", "key"])

    op.add_column("test", sa.Column("code_prefix", sa.String(5), nullable=True))
    op.add_column("test", sa.Column("number", sa.Integer(), nullable=True))
    op.add_column("test", sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "test", sa.Column("rejected_reason", sa.Text(), server_default="", nullable=False)
    )
    # Идея, которая уже была в дизайне и вернулась, — тоже тест: у неё есть план.
    op.execute(
        """
        UPDATE test SET code_prefix = numbered.key, number = numbered.number
        FROM (
            SELECT t.id, team.key,
                   row_number() OVER (PARTITION BY t.team_id ORDER BY t.created_at, t.id) AS number
            FROM test t JOIN team ON team.id = t.team_id
            WHERE t.status <> 'backlog'
               OR EXISTS (SELECT 1 FROM test_plan_version v WHERE v.test_id = t.id)
        ) AS numbered
        WHERE numbered.id = test.id
        """
    )
    op.create_check_constraint(
        op.f("ck_test_code_whole"), "test", "(code_prefix IS NULL) = (number IS NULL)"
    )
    op.create_check_constraint(
        op.f("ck_test_active_has_code"), "test", "status = 'backlog' OR number IS NOT NULL"
    )
    op.create_check_constraint(
        op.f("ck_test_rejected_idea"),
        "test",
        "rejected_at IS NULL OR (status = 'backlog' AND rejected_reason <> '')",
    )
    op.create_unique_constraint(
        "uq_test_company_code", "test", ["company_id", "code_prefix", "number"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_test_company_code", "test", type_="unique")
    for name in ("ck_test_rejected_idea", "ck_test_active_has_code", "ck_test_code_whole"):
        op.drop_constraint(op.f(name), "test", type_="check")
    for column in ("rejected_reason", "rejected_at", "number", "code_prefix"):
        op.drop_column("test", column)
    op.drop_constraint("uq_team_company_key", "team", type_="unique")
    op.drop_constraint(op.f("ck_team_key"), "team", type_="check")
    op.drop_column("team", "key")
