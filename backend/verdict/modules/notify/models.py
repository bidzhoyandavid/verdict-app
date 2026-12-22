"""Письма (tech-spec 3.2, модуль notify; ТЗ S15).

Одна строка — одно письмо конкретному человеку. Запись создаёт api или другой
модуль, отправляет воркер: api наружу не ходит. Пока письмо не отправлено,
строка остаётся `pending` — периодическая задача добирает забытые.

Сырых токенов здесь нет: письму со ссылкой записывается только `email_token_id`,
а сам токен воркер выписывает перед отправкой.
"""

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
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin


class NotificationKind(StrEnum):
    INVITE = "invite"
    PASSWORD_RESET = "password_reset"  # noqa: S105 — вид письма, не секрет
    MEMBER_JOINED = "member_joined"
    # Проверка дизайна (этап 5, S15).
    DESIGN_REVIEW_REQUESTED = "design_review_requested"
    DESIGN_REVIEW_TAKEN = "design_review_taken"
    DESIGN_REVIEW_OVERDUE = "design_review_overdue"
    DESIGN_RETURNED = "design_returned"
    DESIGN_APPROVED = "design_approved"
    DESIGN_PLAN_CHANGED = "design_plan_changed"
    # Тест после одобрения (этап 6, S15).
    PLAN_CHANGE_REQUESTED = "plan_change_requested"
    PLAN_CHANGE_APPROVED = "plan_change_approved"
    PLAN_CHANGE_RETURNED = "plan_change_returned"
    PLAN_CHANGE_OVERDUE = "plan_change_overdue"
    ANALYSIS_DUE = "analysis_due"
    STOPPED_EARLY = "stopped_early"
    DEV_TASK_EDITED = "dev_task_edited"
    # Анализ (этап 7): отклонения ждут подписавшего (15.5), вывод — одобряющих (S11).
    ANALYSIS_CONFIRMATION_NEEDED = "analysis_confirmation_needed"
    CONCLUSION_REVIEW_NEEDED = "conclusion_review_needed"
    # Вывод (этап 8): решение аналитика — автору.
    CONCLUSION_RETURNED = "conclusion_returned"
    CONCLUSION_APPROVED = "conclusion_approved"
    # Решение команды (S14): автору и проверявшему вывод.
    TEST_DECIDED = "test_decided"
    # Каталог (этап 9, S15): непроверенный SQL метрики или предложение продакта — аналитикам.
    METRIC_CHECK_NEEDED = "metric_check_needed"


class NotificationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    # Письмо больше не нужно: ссылку уже использовали или отозвали.
    SKIPPED = "skipped"


class Notification(IdMixin, Base):
    __tablename__ = "notification"

    company_id: Mapped[uuid.UUID]
    # Получатель. Адрес хранится отдельно: почту пользователь может сменить, а
    # письмо ушло на прежнюю, и в журнале должно остаться как было.
    user_id: Mapped[uuid.UUID]
    to_email: Mapped[str] = mapped_column(String(320))
    kind: Mapped[str] = mapped_column(String(40))
    locale: Mapped[str] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(
        String(20), default=NotificationStatus.PENDING, server_default=NotificationStatus.PENDING
    )
    email_token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_token.id", ondelete="CASCADE")
    )
    # Что подставить в шаблон: имена компании, пригласившего, команд. Данных
    # клиента и секретов здесь нет.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_notification_user",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"kind IN ({', '.join(repr(k.value) for k in NotificationKind)})", name="kind"
        ),
        CheckConstraint(
            f"status IN ({', '.join(repr(s.value) for s in NotificationStatus)})", name="status"
        ),
        Index("ix_notification_status_created", "status", "created_at"),
        Index("ix_notification_company", "company_id"),
    )
