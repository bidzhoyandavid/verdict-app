"""Прогон анализа (AnalysisRun, раздел 14; этап 7).

Один прогон — один расчёт теста по замороженной версии плана: откуда данные,
какие отклонения от плана и кто их подтвердил, шаги конвейера, вопросы и
ответы, результат. Повторный анализ после возврата вывода — новый прогон:
прежний остаётся, по нему одобряли или возвращали вывод.

В прогоне — только агрегаты и выводы кода. Строки данных живут в памяти
воркера, пока идёт расчёт (ТЗ 9).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin


class AnalysisSource(StrEnum):
    WAREHOUSE = "warehouse"
    FILE = "file"


class AnalysisPurpose(StrEnum):
    # Анализ по плану: по нему делают вывод, его одобряют или возвращают.
    ANALYSIS = "analysis"
    # Проверка по просьбе в чате отчёта (S12): тот же расчёт с вариацией из
    # закрытого списка. Вывод и статус теста не меняет — это проверка, не
    # замена метода плана.
    CHECK = "check"


class AnalysisStatus(StrEnum):
    # Собирается: источник, инструкции, отклонения (S11a).
    DRAFT = "draft"
    # Есть отклонения от плана — ждёт подтверждения проверявшего аналитика (15.5).
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    QUEUED = "queued"
    RUNNING = "running"
    # Данные разошлись с планом — конвейер ждёт ответа человека (S11).
    WAITING_ANSWER = "waiting_answer"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


# Пока прогон в одном из этих статусов, второй у теста не заводится.
ACTIVE = frozenset(
    {
        AnalysisStatus.DRAFT,
        AnalysisStatus.AWAITING_CONFIRMATION,
        AnalysisStatus.QUEUED,
        AnalysisStatus.RUNNING,
        AnalysisStatus.WAITING_ANSWER,
    }
)


def _check_in(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class AnalysisRun(IdMixin, Base):
    __tablename__ = "analysis_run"

    company_id: Mapped[uuid.UUID] = mapped_column()
    test_id: Mapped[uuid.UUID] = mapped_column()
    purpose: Mapped[str] = mapped_column(
        String(20), default=AnalysisPurpose.ANALYSIS, server_default=AnalysisPurpose.ANALYSIS
    )
    # Проверка — от какого анализа: его отклонения она берёт и с ним её сравнивают.
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column()
    # Что спросил человек — словами из чата; у анализа пусто.
    request: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Версия плана, по которой считают: действующая на момент запуска.
    plan_version_id: Mapped[uuid.UUID] = mapped_column()
    source: Mapped[str] = mapped_column(String(20))
    dataset_id: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(30))
    # Отклонения от плана (15.5): тип, параметры, влияние на мощность.
    deviations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column()
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Шаги конвейера со статусами — для хода анализа (S11, F9).
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    # Вопросы конвейера и ответы людей: ответ при SRM видит аналитик (S11).
    questions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    # Метрики прогона: роль, версия SQL и запрос в журнале (не его строки);
    # метрика без проверенного SQL — с причиной, почему её нет в расчёте.
    queries: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    results: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    error_code: Mapped[str] = mapped_column(String(64), default="", server_default="")
    error_detail: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("source", AnalysisSource), name="source"),
        CheckConstraint(_check_in("purpose", AnalysisPurpose), name="purpose"),
        CheckConstraint(
            "(purpose = 'check') = (parent_run_id IS NOT NULL)", name="check_has_parent"
        ),
        UniqueConstraint("id", "test_id", "company_id", name="uq_analysis_run_id_test_company"),
        ForeignKeyConstraint(
            ["parent_run_id", "test_id", "company_id"],
            ["analysis_run.id", "analysis_run.test_id", "analysis_run.company_id"],
            name="fk_analysis_run_parent",
        ),
        CheckConstraint(_check_in("status", AnalysisStatus), name="status"),
        CheckConstraint("(source = 'file') = (dataset_id IS NOT NULL)", name="file_has_dataset"),
        CheckConstraint("(confirmed_by IS NULL) = (confirmed_at IS NULL)", name="confirmed_pair"),
        ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_analysis_run_test"
        ),
        ForeignKeyConstraint(
            ["plan_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_analysis_run_plan_version",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "test_id", "company_id"],
            ["dataset.id", "dataset.test_id", "dataset.company_id"],
            name="fk_analysis_run_dataset",
        ),
        ForeignKeyConstraint(
            ["confirmed_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_analysis_run_confirmed_by",
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_analysis_run_created_by",
        ),
        Index("ix_analysis_run_test_created", "test_id", "created_at"),
        # Один живой прогон на тест: двойное нажатие «Начать анализ» не плодит два.
        Index(
            "uq_analysis_run_active",
            "test_id",
            unique=True,
            postgresql_where=text(
                "status IN (" + ", ".join(f"'{status.value}'" for status in ACTIVE) + ")"
            ),
        ),
    )
