from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin, TimestampMixin
from verdict.modules.org import team_key


class CompanyStatus(StrEnum):
    ACTIVE = "active"
    # Отключена администратором Verdict: вход запрещён, данные сохраняются (S1).
    DISABLED = "disabled"


class Role(StrEnum):
    OWNER = "owner"
    ANALYST = "analyst"
    PRODUCT = "product"


class UserStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    # Мягкое удаление: авторство тестов и история сохраняются (S2).
    DISABLED = "disabled"


class Locale(StrEnum):
    RU = "ru"
    EN = "en"


def _check_in(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class Company(IdMixin, TimestampMixin, Base):
    __tablename__ = "company"

    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default=CompanyStatus.ACTIVE)
    # Контекст компании (A6): чем занимается, особенности данных — для ассистента.
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # По нему считаются сутки теста: дата запуска, дата остановки (правило 15.3).
    timezone: Mapped[str] = mapped_column(
        String(64), default="Europe/Moscow", server_default="Europe/Moscow"
    )

    __table_args__ = (
        CheckConstraint(_check_in("status", CompanyStatus), name="status"),
        # «Acme» и «acme» — одна фирма: вторая компания с тем же именем разделила бы
        # одну команду на две без доступа к тестам друг друга (урок старого кода).
        Index("uq_company_name_lower", func.lower(name), unique=True),
    )


class User(IdMixin, TimestampMixin, Base):
    """Участник компании. Пароль и сессии — в модуле auth."""

    __tablename__ = "users"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    # Почта уникальна во всём Verdict: пользователь состоит в одной компании (ТЗ 4).
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    role: Mapped[str] = mapped_column(String(20))
    locale: Mapped[str] = mapped_column(String(2), default=Locale.RU)
    status: Mapped[str] = mapped_column(String(20), default=UserStatus.INVITED)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("role", Role), name="role"),
        CheckConstraint(_check_in("status", UserStatus), name="status"),
        CheckConstraint(_check_in("locale", Locale), name="locale"),
        CheckConstraint("email = lower(email)", name="email_lower"),
        # Цель составных внешних ключей участников и одобряющих команд.
        UniqueConstraint("id", "company_id", name="uq_users_id_company"),
        Index("ix_users_company", "company_id"),
    )


def _default_key(context: Any) -> str:
    return team_key.suggest(str(context.get_current_parameters()["name"]))


class Team(IdMixin, TimestampMixin, Base):
    __tablename__ = "team"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    name: Mapped[str] = mapped_column(String(200))
    # Сокращение для номеров тестов: GR → GR-001. Свободное подбирает сервис.
    key: Mapped[str] = mapped_column(String(5), default=_default_key)
    # Описание передаётся ассистенту как контекст команды (S2b-1).
    description: Mapped[str] = mapped_column(Text, default="", server_default="")

    __table_args__ = (
        UniqueConstraint("id", "company_id", name="uq_team_id_company"),
        UniqueConstraint("company_id", "key", name="uq_team_company_key"),
        CheckConstraint(f"key ~ '{team_key.KEY_PATTERN}'", name="key"),
        Index("uq_team_company_name_lower", "company_id", func.lower(name), unique=True),
    )


class _TeamLink:
    """Связь команды и пользователя одной компании.

    Составные ключи (team_id, company_id) и (user_id, company_id): база сама не
    даст добавить в команду пользователя чужой компании — изоляция не держится
    только на коде сервиса.
    """

    team_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    company_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


def _link_args(table: str) -> tuple[Any, ...]:
    return (
        ForeignKeyConstraint(
            ["team_id", "company_id"],
            ["team.id", "team.company_id"],
            name=f"fk_{table}_team",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["user_id", "company_id"],
            ["users.id", "users.company_id"],
            name=f"fk_{table}_user",
        ),
        Index(f"ix_{table}_user", "user_id"),
    )


class TeamMember(_TeamLink, Base):
    __tablename__ = "team_member"
    __table_args__ = _link_args("team_member")


class TeamApprover(_TeamLink, Base):
    """Кто одобряет тесты команды (A5, правило 15.4). Только владельцы и аналитики."""

    __tablename__ = "team_approver"
    __table_args__ = _link_args("team_approver")
