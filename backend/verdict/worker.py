"""Очередь задач на PostgreSQL (tech-spec D4).

Всё долгое и внешнее — хранилища клиента, модель, почта — выполняется
задачами отсюда; api только ставит их в очередь.

Запуск воркера: verdict worker (см. verdict/cli.py).
"""

from __future__ import annotations

import procrastinate
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verdict.config import get_settings
from verdict.core.db import make_engine, make_sessionmaker

# Модули с задачами регистрируются здесь по мере появления (tasks.py модулей).
TASK_MODULES = [
    "verdict.modules.system.tasks",
    "verdict.modules.auth.tasks",
    "verdict.modules.notify.tasks",
    "verdict.modules.warehouse.tasks",
    "verdict.modules.catalog.tasks",
    "verdict.modules.tests.tasks",
    "verdict.modules.assistant.tasks",
    "verdict.modules.analysis.tasks",
]

app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=get_settings().conninfo),
    import_paths=TASK_MODULES,
)


# Своё соединение с базой: задачи работают вне запроса, пула api у них нет.
# Создаётся при первой задаче — импорт модуля не должен открывать соединений.
_sessions: async_sessionmaker[AsyncSession] | None = None


def worker_sessions() -> async_sessionmaker[AsyncSession]:
    global _sessions
    if _sessions is None:
        _sessions = make_sessionmaker(make_engine(get_settings()))
    return _sessions


def use_sessions(sessions: async_sessionmaker[AsyncSession] | None) -> None:
    """Подменить фабрику сессий. Нужна тестам: задача должна видеть их транзакцию."""
    global _sessions
    _sessions = sessions
