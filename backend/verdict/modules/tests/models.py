"""Тест, версии его плана и переписка с ассистентом (T1–T10, H1, раздел 14).

Устройство то же, что у каталога: объект хранит то, что живёт («как
называется», «в какой команде», «в каком статусе», «за кем закреплён»), версия
плана — то, что замораживается (поля дизайна и предрасчёт). Версия
append-only: правка поля создаёт следующую, замороженную не меняют ни сервис,
ни запрос в обход — это запрещает триггер базы, как на этапе 3.

Почему план — отдельная таблица, а не колонки теста: одобрение этапа 5
ссылается на номер версии, а анализ этапа 7 обязан идти строго по одобренной
(правила 15.2 и 15.4). Если поля плана править прямо в тесте, одобренного
документа не существует — есть только текущее состояние.

Статусы и переходы — раздел 5; менять их можно только через `transitions.py`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verdict.core.db import Base, IdMixin, TimestampMixin


class TestStatus(StrEnum):
    """Тринадцать статусов раздела 5. Этап 4 живёт в первых трёх.

    Остальные объявлены сразу: по ним считается колонка канбана (S6) и строится
    проверка переходов, а добавлять значения в `CHECK` по одному на этап —
    лишние миграции без выгоды.
    """

    BACKLOG = "backlog"
    DESIGN = "design"
    DESIGN_RETURNED = "design_returned"
    DESIGN_REVIEW = "design_review"
    APPROVED = "approved"
    RUNNING = "running"
    STOPPED_EARLY = "stopped_early"
    ANALYSIS_DUE = "analysis_due"
    ANALYSIS = "analysis"
    CONCLUSION_REVIEW = "conclusion_review"
    CONCLUSION_RETURNED = "conclusion_returned"
    CONCLUDED = "concluded"
    DECIDED = "decided"


class BoardColumn(StrEnum):
    """Колонка канбана (S6): несколько статусов живут в одной колонке."""

    BACKLOG = "backlog"
    DESIGN = "design"
    DESIGN_REVIEW = "design_review"
    DEVELOPMENT = "development"
    RUNNING = "running"
    ANALYSIS = "analysis"
    DECISION = "decision"


# Колонка — свойство статуса, а не отдельное поле: иначе два источника правды.
COLUMN_OF: dict[TestStatus, BoardColumn] = {
    TestStatus.BACKLOG: BoardColumn.BACKLOG,
    TestStatus.DESIGN: BoardColumn.DESIGN,
    TestStatus.DESIGN_RETURNED: BoardColumn.DESIGN,
    TestStatus.DESIGN_REVIEW: BoardColumn.DESIGN_REVIEW,
    TestStatus.APPROVED: BoardColumn.DEVELOPMENT,
    TestStatus.RUNNING: BoardColumn.RUNNING,
    TestStatus.STOPPED_EARLY: BoardColumn.ANALYSIS,
    TestStatus.ANALYSIS_DUE: BoardColumn.ANALYSIS,
    TestStatus.ANALYSIS: BoardColumn.ANALYSIS,
    TestStatus.CONCLUSION_REVIEW: BoardColumn.ANALYSIS,
    TestStatus.CONCLUSION_RETURNED: BoardColumn.ANALYSIS,
    TestStatus.CONCLUDED: BoardColumn.ANALYSIS,
    TestStatus.DECIDED: BoardColumn.DECISION,
}


class Turn(StrEnum):
    """Чей ход (раздел 5, «Кто действует»): от этого — «у кого сейчас» и «Ждут меня»."""

    # Идея в бэклоге, идущий тест и принятое решение никого не ждут: «Ждут меня» —
    # только то, что требует действия.
    NOBODY = "nobody"
    AUTHOR = "author"
    # Взявший проверку, а пока никто не взял — весь пул одобряющих команды.
    POOL = "pool"
    # Подписавший действующий план (`plan_signers`): проверяет отклонения и вывод.
    SIGNERS = "signers"
    # «Продакт или аналитик»: анализ начинает и ведёт любой из них.
    AUTHOR_AND_SIGNERS = "author_and_signers"


# Таблица раздела 5 целиком: у каждого статуса — чей ход. Тест держит её полной.
TURN_OF: dict[TestStatus, Turn] = {
    TestStatus.BACKLOG: Turn.NOBODY,
    TestStatus.DESIGN: Turn.AUTHOR,
    TestStatus.DESIGN_RETURNED: Turn.AUTHOR,
    TestStatus.DESIGN_REVIEW: Turn.POOL,
    TestStatus.APPROVED: Turn.AUTHOR,
    TestStatus.RUNNING: Turn.NOBODY,
    TestStatus.STOPPED_EARLY: Turn.POOL,
    TestStatus.ANALYSIS_DUE: Turn.AUTHOR_AND_SIGNERS,
    TestStatus.ANALYSIS: Turn.AUTHOR_AND_SIGNERS,
    TestStatus.CONCLUSION_REVIEW: Turn.SIGNERS,
    TestStatus.CONCLUSION_RETURNED: Turn.AUTHOR_AND_SIGNERS,
    TestStatus.CONCLUDED: Turn.AUTHOR,
    TestStatus.DECIDED: Turn.NOBODY,
}


class Platform(StrEnum):
    """Где идёт тест (S7). `other` — чтобы форма не упиралась в список."""

    WEB = "web"
    IOS = "ios"
    ANDROID = "android"
    BACKEND = "backend"
    OTHER = "other"


class RandomizationUnit(StrEnum):
    """Единица рандомизации (T5): от неё зависит метод анализа этапа 7."""

    USER = "user"
    SESSION = "session"
    DEVICE = "device"
    ACCOUNT = "account"
    OTHER = "other"


class MessageRole(StrEnum):
    """Кто сказал (T10). `tool` — результат инструмента в ходе шага агента,
    `event` — что нашёл код (например, конвейер анализа): повод для агента
    заговорить; автора у события нет, на экране его нет."""

    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
    EVENT = "event"


class ApprovalKind(StrEnum):
    """Под чем подписываются (раздел 14). Этап 5 живёт в первом."""

    DESIGN = "design"
    CONCLUSION = "conclusion"
    PLAN_CHANGE = "plan_change"


class ApprovalDecision(StrEnum):
    APPROVED = "approved"
    RETURNED = "returned"


class PlanChangeStatus(StrEnum):
    """Просьба изменить одобренный план (правило 15.3)."""

    PENDING = "pending"
    APPROVED = "approved"
    RETURNED = "returned"
    # Передумал тот, кто просил.
    WITHDRAWN = "withdrawn"
    # Тест остановили досрочно: решать больше не о чем.
    CANCELLED = "cancelled"


class DecisionKind(StrEnum):
    """Решение команды (S14, V8)."""

    SHIP = "ship"
    NO_SHIP = "no_ship"
    # Новая версия плана с повторным одобрением (15.3); тест идёт дальше.
    EXTEND = "extend"


class StopReason(StrEnum):
    """Почему остановили досрочно (S10b)."""

    HARM = "harm"
    NOT_NEEDED = "not_needed"
    ALREADY_VISIBLE = "already_visible"


def _check_in(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class Test(IdMixin, TimestampMixin, Base):
    """Тест команды (T1): название, статус, кто ведёт и кто проверяет.

    Поля короткой формы S7 живут здесь, а не в версии плана: они заполняются до
    того, как план вообще появился, и правятся свободно, пока тест в дизайне.
    """

    __tablename__ = "test"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("company.id"))
    team_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(200))
    # Номер теста (GR-001) выдаётся при переходе в дизайн и не меняется, даже
    # если команда сменит сокращение: на него ссылаются письма и задачи.
    code_prefix: Mapped[str | None] = mapped_column(String(5))
    number: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(30), default=TestStatus.BACKLOG)
    # Идея не стоит теста: остаётся в бэклоге с причиной, чтобы к ней не возвращались
    # вслепую. Не статус — жизненный цикл раздела 5 начинается с дизайна.
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_reason: Mapped[str] = mapped_column(Text, default="", server_default="")

    # Короткая форма S7. Для бэклога обязательно только название, поэтому
    # остальное пустое по умолчанию, а не NOT NULL без значения.
    change: Mapped[str] = mapped_column(Text, default="", server_default="")
    hypothesis: Mapped[str] = mapped_column(Text, default="", server_default="")
    audience: Mapped[str] = mapped_column(Text, default="", server_default="")
    platform: Mapped[str] = mapped_column(String(20), default=Platform.WEB)
    planned_start: Mapped[date | None] = mapped_column(Date)

    # Главная метрика: только из каталога (S7). Ссылка на метрику, не на её
    # версию: конкретную версию SQL замораживает план при одобрении.
    primary_metric_id: Mapped[uuid.UUID | None] = mapped_column()

    author_id: Mapped[uuid.UUID | None] = mapped_column()
    # За кем проверка: выбранный автором или взявший сам; пусто — тест в пуле.
    # Хранится здесь — «у кого сейчас» нужно карточке S6, а не версии плана.
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column()
    # Когда проверку взяли. Отдельно от `reviewer_id`: выбранный аналитик ещё не
    # взявший, и до этого момента автор вправе отозвать тест (S8b).
    review_taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Напоминание «никто не взял» (15.4) уходит один раз на каждую отправку.
    review_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Комментарий автора к отправке (S8b).
    review_comment: Mapped[str] = mapped_column(Text, default="", server_default="")

    # Действующая версия плана. Не «последняя»: после одобрения появляются
    # просьбы об изменении, и отклонённая тоже остаётся версией (15.3).
    approved_version_id: Mapped[uuid.UUID | None] = mapped_column()

    # День запуска. Не выводится из `started_at`: компания сменит пояс, и та же
    # полночь пришлась бы на соседний день.
    started_on: Mapped[date | None] = mapped_column(Date)
    # Первый день, когда тест пора анализировать, — по поясу компании.
    planned_stop: Mapped[date | None] = mapped_column(Date)
    stop_reason: Mapped[str | None] = mapped_column(String(20))
    stop_details: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Даты жизни теста, факт.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Когда статус поменялся: по нему считается «сколько ждёт» на карточке S6.
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("status", TestStatus), name="status"),
        CheckConstraint(_check_in("platform", Platform), name="platform"),
        CheckConstraint("(code_prefix IS NULL) = (number IS NULL)", name="code_whole"),
        CheckConstraint("status = 'backlog' OR number IS NOT NULL", name="active_has_code"),
        CheckConstraint(
            "rejected_at IS NULL OR (status = 'backlog' AND rejected_reason <> '')",
            name="rejected_idea",
        ),
        UniqueConstraint("company_id", "code_prefix", "number", name="uq_test_company_code"),
        CheckConstraint(
            "review_taken_at IS NULL OR reviewer_id IS NOT NULL", name="taken_by_someone"
        ),
        CheckConstraint(_check_in("stop_reason", StopReason), name="stop_reason"),
        CheckConstraint(
            "(stop_reason IS NULL AND status <> 'stopped_early') "
            "OR (stop_reason IS NOT NULL AND stop_details <> '')",
            name="early_stop_explained",
        ),
        # use_alter: таблицы ссылаются друг на друга, порядок создания не вывести.
        ForeignKeyConstraint(
            ["approved_version_id", "id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_test_approved_version",
            use_alter=True,
        ),
        UniqueConstraint("id", "company_id", name="uq_test_id_company"),
        ForeignKeyConstraint(
            ["team_id", "company_id"],
            ["team.id", "team.company_id"],
            name="fk_test_team",
        ),
        ForeignKeyConstraint(
            ["primary_metric_id", "company_id"],
            ["metric.id", "metric.company_id"],
            name="fk_test_primary_metric",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["author_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_author",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["reviewer_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_reviewer",
            ondelete="SET NULL",
        ),
        # Название уникально среди живых тестов: удалённый не мешает занять имя.
        Index(
            "uq_test_company_name_lower",
            "company_id",
            func.lower(name),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_test_company_status", "company_id", "status"),
        Index("ix_test_team", "team_id"),
    )

    @property
    def code(self) -> str | None:
        """Номер для людей: GR-001. У идеи в бэклоге его ещё нет."""
        return f"{self.code_prefix}-{self.number:03d}" if self.number is not None else None

    @property
    def title(self) -> str:
        return f"{self.code} {self.name}" if self.code else self.name


class TestPlanVersion(IdMixin, Base):
    """Версия плана теста (T9, H1): документ, под которым подписываются.

    Поля плана лежат в JSONB одним документом, а не колонками: их состав ещё
    меняется этапами 5 и 7, а сравнивать и замораживать нужно документ целиком.
    Что в нём допустимо — задают схемы `schemas.py`, а не база.

    `frozen_at` ставится отправкой на проверку (этап 5). После этого строка не
    меняется: правка создаёт следующий номер.
    """

    __tablename__ = "test_plan_version"

    test_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    number: Mapped[int] = mapped_column(Integer)

    # Поля дизайна: метрики, единица рандомизации, варианты и доли, аудитория,
    # исключения, критерий решения, метод, снижение дисперсии (раздел 14).
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Предрасчёт: выборка, срок, мощность, MDE. Считает код (`abex`), не модель.
    estimate: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # План сравнений: метод и поправки по метрикам (`analysis/comparisons.py`).
    # Замораживается с версией: анализ не выбирает метод заново.
    analysis: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Ответы на обязательные вопросы ассистента: без полного набора тест не
    # уходит на проверку (T3). Список вопросов — в коде, не в промпте.
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")

    # Версии SQL, по которым считался предрасчёт: тест не должен поехать от
    # того, что в каталоге появилась новая версия метрики (раздел 14).
    metric_version_id: Mapped[uuid.UUID | None] = mapped_column()
    example_version_id: Mapped[uuid.UUID | None] = mapped_column()
    # Запрос базовых значений: по нему экран показывает «Показать запрос» (S8).
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column()

    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("number >= 1", name="number_positive"),
        UniqueConstraint("test_id", "number", name="uq_test_plan_version_test_number"),
        UniqueConstraint("id", "company_id", name="uq_test_plan_version_id_company"),
        # Цель внешнего ключа одобрения: версия обязана быть версией этого теста.
        UniqueConstraint(
            "id", "test_id", "company_id", name="uq_test_plan_version_id_test_company"
        ),
        ForeignKeyConstraint(
            ["test_id", "company_id"],
            ["test.id", "test.company_id"],
            name="fk_test_plan_version_test",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["metric_version_id", "company_id"],
            ["metric_version.id", "metric_version.company_id"],
            name="fk_test_plan_version_metric_version",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["example_version_id", "company_id"],
            ["query_example_version.id", "query_example_version.company_id"],
            name="fk_test_plan_version_example_version",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["created_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_plan_version_created_by",
            ondelete="SET NULL",
        ),
        Index("ix_test_plan_version_test", "test_id"),
    )


class Approval(IdMixin, Base):
    """Решение аналитика о версии плана (R5, раздел 14). Только добавляется.

    Подпись не правят и не стирают, а автор не подписывает свой тест — это
    держат триггеры базы (миграция 0015), а не только сервис.
    """

    __tablename__ = "approval"

    test_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    plan_version_id: Mapped[uuid.UUID] = mapped_column()
    reviewer_id: Mapped[uuid.UUID] = mapped_column()
    kind: Mapped[str] = mapped_column(String(20))
    decision: Mapped[str] = mapped_column(String(20))
    comment: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Имена полей плана, к которым относится возврат (S9b-2): их подсветит S8.
    field_refs: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    # Вывод одобряют по конкретному прогону: числа, которые аналитик видел (этап 8).
    analysis_run_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(_check_in("kind", ApprovalKind), name="kind"),
        CheckConstraint(
            "(kind = 'conclusion') = (analysis_run_id IS NOT NULL)", name="conclusion_has_run"
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "test_id", "company_id"],
            ["analysis_run.id", "analysis_run.test_id", "analysis_run.company_id"],
            name="fk_approval_analysis_run",
        ),
        CheckConstraint(_check_in("decision", ApprovalDecision), name="decision"),
        CheckConstraint("decision = 'approved' OR comment <> ''", name="return_has_comment"),
        ForeignKeyConstraint(
            ["plan_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_approval_plan_version",
        ),
        ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_approval_test"
        ),
        ForeignKeyConstraint(
            ["reviewer_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_approval_reviewer",
        ),
        Index("ix_approval_test_created", "test_id", "created_at"),
    )


class PlanChange(IdMixin, Base):
    """Просьба изменить одобренный план: что просят, почему и чем кончилось (15.3).

    Статус теста она не меняет: пока решения нет, действует прежняя версия.
    Подпись аналитика — отдельная строка `approval` с видом `plan_change`.
    """

    __tablename__ = "plan_change"

    test_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    base_version_id: Mapped[uuid.UUID] = mapped_column()
    version_id: Mapped[uuid.UUID] = mapped_column()
    requested_by: Mapped[uuid.UUID] = mapped_column()
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=PlanChangeStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # «Дата остановки пришла, а решения нет» — уведомление уходит один раз.
    overdue_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_check_in("status", PlanChangeStatus), name="status"),
        CheckConstraint("reason <> ''", name="has_reason"),
        CheckConstraint("(status = 'pending') = (closed_at IS NULL)", name="closed"),
        ForeignKeyConstraint(
            ["base_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_plan_change_base_version",
        ),
        ForeignKeyConstraint(
            ["version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_plan_change_version",
        ),
        ForeignKeyConstraint(
            ["requested_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_plan_change_requested_by",
        ),
        Index("ix_plan_change_test", "test_id", "created_at"),
        # Две просьбы разом нельзя: вторая была бы основана на неизвестном плане.
        Index(
            "uq_plan_change_pending",
            "test_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )


class DevTask(IdMixin, TimestampMixin, Base):
    """Задача на разработку (S16): одна на тест, текст по разделам.

    Параметров эксперимента здесь нет: их показывает `devtask.parameters` из
    действующего плана. `plan_version_id` — план, при котором писали текст.
    """

    __tablename__ = "dev_task"

    test_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    plan_version_id: Mapped[uuid.UUID] = mapped_column()
    flag_key: Mapped[str] = mapped_column(String(100), default="", server_default="")
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    logging: Mapped[str] = mapped_column(Text, default="", server_default="")
    acceptance: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Растёт с каждой правкой: по нему видно, что текст менял кто-то ещё.
    revision: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[uuid.UUID] = mapped_column()

    __table_args__ = (
        UniqueConstraint("test_id", name="uq_dev_task_test"),
        ForeignKeyConstraint(
            ["plan_version_id", "test_id", "company_id"],
            ["test_plan_version.id", "test_plan_version.test_id", "test_plan_version.company_id"],
            name="fk_dev_task_plan_version",
        ),
        ForeignKeyConstraint(
            ["updated_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_dev_task_updated_by",
        ),
    )


class Message(IdMixin, Base):
    """Сообщение переписки с ассистентом внутри теста (T10).

    Хранится и вопрос человеку, и ответ модели, и результат инструмента: по
    этой же таблице цикл агента восстанавливает разговор после остановки на
    вопросе (HITL, tech-spec 5.1).
    """

    __tablename__ = "message"

    test_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    role: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Чем занят шаг: имя инструмента, экран, номер вопроса. Строк данных здесь
    # нет и быть не может — в модель уходят только схема, SQL и агрегаты (ТЗ 9).
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Автор сообщения человека; у модели и инструмента — пусто.
    author_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(_check_in("role", MessageRole), name="role"),
        CheckConstraint("(role = 'user') = (author_id IS NOT NULL)", name="author_only_for_user"),
        UniqueConstraint("id", "company_id", name="uq_message_id_company"),
        ForeignKeyConstraint(
            ["test_id", "company_id"],
            ["test.id", "test.company_id"],
            name="fk_message_test",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["author_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_message_author",
            ondelete="SET NULL",
        ),
        Index("ix_message_test_created", "test_id", "created_at"),
    )


class TestDecision(IdMixin, Base):
    """Решение по тесту (S14): что решили, почему и по какому анализу. Только добавляется.

    «Выкатить» и «не выкатывать» закрывают тест. «Продлить» — просьба изменить
    план (`plan_change`): пока её не одобрят, тест ждёт в «Вывод готов»; отказ —
    и решают заново, поэтому решений у теста может быть несколько.
    """

    __tablename__ = "test_decision"

    test_id: Mapped[uuid.UUID] = mapped_column()
    company_id: Mapped[uuid.UUID] = mapped_column()
    kind: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID] = mapped_column()
    analysis_run_id: Mapped[uuid.UUID] = mapped_column()
    plan_change_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(_check_in("kind", DecisionKind), name="kind"),
        CheckConstraint("reason <> ''", name="has_reason"),
        CheckConstraint(
            "(kind = 'extend') = (plan_change_id IS NOT NULL)", name="extend_has_change"
        ),
        ForeignKeyConstraint(
            ["test_id", "company_id"], ["test.id", "test.company_id"], name="fk_test_decision_test"
        ),
        ForeignKeyConstraint(
            ["decided_by", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_test_decision_decided_by",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "test_id", "company_id"],
            ["analysis_run.id", "analysis_run.test_id", "analysis_run.company_id"],
            name="fk_test_decision_analysis_run",
        ),
        ForeignKeyConstraint(
            ["plan_change_id"], ["plan_change.id"], name="fk_test_decision_plan_change"
        ),
        Index("ix_test_decision_test_created", "test_id", "created_at"),
    )
