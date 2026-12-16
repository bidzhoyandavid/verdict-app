"""Очередь задач на PostgreSQL (tech-spec D4).

Всё долгое и внешнее — хранилища клиента, модель, почта — выполняется
задачами отсюда; api только ставит их в очередь.

Запуск воркера: verdict worker (см. verdict/cli.py).
"""

from __future__ import annotations

import procrastinate

from verdict.config import get_settings

# Модули с задачами регистрируются здесь по мере появления (tasks.py модулей).
TASK_MODULES = ["verdict.modules.system.tasks"]

app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=get_settings().conninfo),
    import_paths=TASK_MODULES,
)
