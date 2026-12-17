"""Все модели в одном месте — для метаданных Alembic.

Новый модуль с таблицами добавляет сюда импорт своего models.py.
"""

from verdict.core.db import Base
from verdict.modules.audit.models import AuditLog
from verdict.modules.llm.models import LLMCall

__all__ = ["AuditLog", "Base", "LLMCall"]
