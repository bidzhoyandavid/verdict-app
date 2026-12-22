"""Все модели в одном месте — для метаданных Alembic.

Новый модуль с таблицами добавляет сюда импорт своего models.py.
"""

from verdict.core.db import Base
from verdict.modules.analysis.models import AnalysisRun
from verdict.modules.audit.models import AuditLog
from verdict.modules.auth.models import AuthSession, Credential, EmailToken, LoginAttempt
from verdict.modules.catalog.models import (
    Metric,
    MetricVersion,
    QueryExample,
    QueryExampleVersion,
)
from verdict.modules.files.models import Dataset
from verdict.modules.llm.models import LLMCall
from verdict.modules.notify.models import Notification
from verdict.modules.org.models import Company, Team, TeamApprover, TeamMember, User
from verdict.modules.tests.models import Approval, Message, Test, TestPlanVersion
from verdict.modules.warehouse.models import (
    Connection,
    ConnectionCheckRun,
    QueryLimit,
    QueryRun,
    VisibleTable,
)

__all__ = [
    "AnalysisRun",
    "Approval",
    "AuditLog",
    "AuthSession",
    "Base",
    "Company",
    "Connection",
    "ConnectionCheckRun",
    "Credential",
    "Dataset",
    "EmailToken",
    "LLMCall",
    "LoginAttempt",
    "Message",
    "Metric",
    "MetricVersion",
    "Notification",
    "QueryExample",
    "QueryExampleVersion",
    "QueryLimit",
    "QueryRun",
    "Team",
    "TeamApprover",
    "TeamMember",
    "Test",
    "TestPlanVersion",
    "User",
    "VisibleTable",
]
