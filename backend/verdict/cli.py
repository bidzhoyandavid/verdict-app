"""Команда `verdict`: запуск процессов, дальше — doctor, eval, update (tech-spec 5.5, 14).

    verdict api [--host 0.0.0.0] [--port 8000] [--reload]
    verdict worker [--queue system ...]
    verdict company create --name … --owner-email … --owner-name … [--locale ru]
    verdict company disable|enable --name …
    verdict llm check
    verdict eval [--dir backend/tests/golden/live] [--json]

Почему не голые `uvicorn` и `procrastinate worker`: на Windows оба поднимают
Proactor-цикл, а асинхронный psycopg работает только на Selector. Здесь цикл
выбирается один раз для всех процессов; в Docker (Linux) разницы нет.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

import uvicorn

from verdict.config import get_settings
from verdict.core.logging import configure_logging
from verdict.core.sentry import init_sentry
from verdict.modules.org.models import CompanyStatus, Locale


def _run(main: Callable[[], Coroutine[Any, Any, None]]) -> None:
    if sys.platform == "win32":
        asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(main())


APP_FACTORY = "verdict.main:create_app"
PACKAGE_DIR = Path(__file__).resolve().parent


def run_api(host: str, port: int, *, reload: bool = False) -> None:
    options: dict[str, Any] = {
        "factory": True,
        "host": host,
        "port": port,
        # Логи настраивает приложение (core/logging), не uvicorn.
        "log_config": None,
        "proxy_headers": True,
    }
    if reload:
        # Перезапуск — только для разработки. Приложение uvicorn поднимает в
        # дочернем процессе и там сам берёт Selector-цикл и на Windows.
        uvicorn.run(APP_FACTORY, reload=True, reload_dirs=[str(PACKAGE_DIR)], **options)
        return
    _run(uvicorn.Server(uvicorn.Config(APP_FACTORY, **options)).serve)


def run_worker(queues: list[str] | None) -> None:
    settings = get_settings()
    configure_logging(settings)
    init_sentry(settings, component="worker")

    from verdict.worker import app

    async def main() -> None:
        async with app.open_async():
            # Без queues procrastinate слушает все очереди; None он не принимает.
            if queues:
                await app.run_worker_async(queues=queues)
            else:
                await app.run_worker_async()

    _run(main)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="verdict")
    commands = parser.add_subparsers(dest="command", required=True)

    api = commands.add_parser("api", help="HTTP API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--reload", action="store_true", help="перезапуск при правке кода (dev)")

    worker = commands.add_parser("worker", help="воркер очереди задач")
    worker.add_argument("--queue", action="append", dest="queues", help="очередь; по умолчанию все")

    company = commands.add_parser("company", help="компании (администратор Verdict)")
    company_commands = company.add_subparsers(dest="company_command", required=True)
    create = company_commands.add_parser("create", help="завести компанию и владельца")
    create.add_argument("--name", required=True)
    create.add_argument("--owner-email", required=True)
    create.add_argument("--owner-name", required=True)
    create.add_argument("--locale", choices=[locale.value for locale in Locale], default="ru")
    for action, text in (("disable", "закрыть доступ компании"), ("enable", "вернуть доступ")):
        company_commands.add_parser(action, help=text).add_argument("--name", required=True)

    llm = commands.add_parser("llm", help="провайдер модели")
    llm_commands = llm.add_subparsers(dest="llm_command", required=True)
    llm_commands.add_parser("check", help="тестовый вызов модели из настроек")

    evaluate = commands.add_parser("eval", help="сценарии дизайна на живой модели")
    evaluate.add_argument("--dir", dest="directory", help="папка сценариев")
    evaluate.add_argument("--json", action="store_true", help="отчёт машине, не человеку")

    args = parser.parse_args(argv)
    if args.command == "api":
        run_api(args.host, args.port, reload=args.reload)
    elif args.command == "worker":
        run_worker(args.queues)
    elif args.command == "company":
        sys.exit(run_company(args))
    elif args.command == "llm":
        sys.exit(run_llm())
    elif args.command == "eval":
        sys.exit(run_eval(args))


def run_llm() -> int:
    from verdict import admin

    codes: list[int] = []

    async def main() -> None:
        codes.append(await admin.check_llm())

    _run(main)
    return codes[0]


def run_eval(args: argparse.Namespace) -> int:
    from verdict import admin

    codes: list[int] = []

    async def main() -> None:
        directory = Path(args.directory) if args.directory else None
        codes.append(await admin.run_eval(directory=directory, as_json=args.json))

    _run(main)
    return codes[0]


def run_company(args: argparse.Namespace) -> int:
    from verdict import admin

    codes: list[int] = []

    async def main() -> None:
        if args.company_command == "create":
            codes.append(
                await admin.run_create(
                    name=args.name,
                    owner_email=args.owner_email,
                    owner_name=args.owner_name,
                    locale=Locale(args.locale),
                )
            )
        else:
            status = (
                CompanyStatus.DISABLED
                if args.company_command == "disable"
                else CompanyStatus.ACTIVE
            )
            codes.append(await admin.run_set_status(name=args.name, status=status))

    _run(main)
    return codes[0]


if __name__ == "__main__":
    main()
