"""Таблицы входа (tech-spec 7): пароли, сессии, попытки входа, токены из писем.

Сырые секреты не хранятся нигде: пароль — argon2, токены сессий и ссылок — sha256.
Утечка базы не даёт ни войти, ни перейти по ссылке.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin


class TokenPurpose(StrEnum):
    INVITE = "invite"
    RESET = "reset"


def _user_fk(table: str) -> ForeignKeyConstraint:
    # Составной ключ: запись не может указывать на пользователя с другой company_id.
    return ForeignKeyConstraint(
        ["user_id", "company_id"],
        ["users.id", "users.company_id"],
        name=f"fk_{table}_user",
        ondelete="CASCADE",
    )


class Credential(Base):
    """Пароль пользователя. Отдельно от users: таблица org не знает про секреты."""

    __tablename__ = "credential"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    password_hash: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuthSession(IdMixin, Base):
    """Серверная сессия. В cookie — сырой токен, здесь — его sha256."""

    __tablename__ = "auth_session"

    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    user_id: Mapped[uuid.UUID]
    company_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Чтобы человек узнал свои устройства в списке сессий; обрезан, это не данные.
    user_agent: Mapped[str] = mapped_column(String(300), default="", server_default="")

    __table_args__ = (
        _user_fk("auth_session"),
        Index("ix_auth_session_user", "user_id"),
        Index("ix_auth_session_expires", "expires_at"),
    )


class LoginAttempt(IdMixin, Base):
    """Неудачные попытки входа для блокировки (S1: 5 за 15 минут).

    Ключ — почта как введена (нормализованная), а не пользователь: иначе блокировка
    выдавала бы, существует ли адрес. Успешный вход стирает неудачи этой почты.
    """

    __tablename__ = "login_attempt"

    email: Mapped[str] = mapped_column(String(320))
    succeeded: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_login_attempt_email_created", "email", "created_at"),)


class EmailToken(IdMixin, Base):
    """Ссылка из письма: приглашение или сброс пароля.

    Запись создаёт api, а токен выписывает воркер прямо перед отправкой письма:
    сырого токена нет ни в базе, ни в очереди задач. Повторная отправка выписывает
    новый токен поверх старого — старая ссылка перестаёт работать.
    """

    __tablename__ = "email_token"

    company_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    purpose: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), unique=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        _user_fk("email_token"),
        CheckConstraint(
            f"purpose IN ({', '.join(repr(p.value) for p in TokenPurpose)})", name="purpose"
        ),
        Index("ix_email_token_user", "user_id", "purpose"),
    )
