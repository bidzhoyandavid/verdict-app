"""Все модели в одном месте — для метаданных Alembic.

Новый модуль с таблицами добавляет сюда импорт своего models.py.
"""

from verdict.core.db import Base
from verdict.modules.audit.models import AuditLog
from verdict.modules.auth.models import AuthSession, Credential, EmailToken, LoginAttempt
from verdict.modules.llm.models import LLMCall
from verdict.modules.notify.models import Notification
from verdict.modules.org.models import Company, Team, TeamApprover, TeamMember, User

__all__ = [
    "AuditLog",
    "AuthSession",
    "Base",
    "Company",
    "Credential",
    "EmailToken",
    "LLMCall",
    "LoginAttempt",
    "Notification",
    "Team",
    "TeamApprover",
    "TeamMember",
    "User",
]
