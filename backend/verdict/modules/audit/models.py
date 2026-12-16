from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin


class AuditLog(IdMixin, Base):
    """Журнал действий (F3). Только вставка: записи не меняются и не удаляются.

    company_id и actor_id — внешние ключи на компанию и пользователя (с этапа 1).
    company_id пуст у действий администратора Verdict и системы.
    """

    __tablename__ = "audit_log"

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("company.id"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(100))
    object_type: Mapped[str] = mapped_column(String(100))
    object_id: Mapped[uuid.UUID | None]
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    __table_args__ = (
        Index("ix_audit_log_company_created", "company_id", "created_at"),
        Index("ix_audit_log_object", "object_type", "object_id"),
    )
