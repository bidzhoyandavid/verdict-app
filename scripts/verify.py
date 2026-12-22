"""Проверка этапов: контрольные наборы 0…N одной командой (ТЗ 17.1, tech-spec 15.5).

    uv run --project backend python scripts/verify.py --up-to 0
    uv run --project backend python scripts/verify.py --up-to 0 --report report.md

Без --database-url поднимает чистое окружение из deploy/compose.test.yml и
убирает его в конце. С --database-url (или TEST_DATABASE_URL) берёт готовую
базу — так в CI, где база — сервис GitHub Actions.

Прогоняет все шаги, даже если один упал, и печатает отчёт в Markdown — его
вставляют в файл итерации. Код выхода ненулевой, если хоть что-то упало.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
COMPOSE_TEST = ROOT / "deploy" / "compose.test.yml"
COMPOSE_TEST_DB = "postgresql://verdict:verdict@localhost:5434/verdict_test"
# Окружение проверок из deploy/compose.test.yml: Mailpit на сдвинутых портах. Порт SMTP
# переопределяется: Windows бывает резервирует 1024–1123, и compose читает ту же переменную.
COMPOSE_TEST_MAIL = {
    "E2E_SMTP_PORT": os.environ.get("E2E_SMTP_PORT", "1026"),
    "E2E_MAILPIT_URL": "http://127.0.0.1:8026",
}
# Витрины клиента оттуда же (этап 2): адаптеры ходят в них по этим портам.
COMPOSE_TEST_WAREHOUSE = {"TEST_WAREHOUSE_PG_PORT": "5436", "TEST_WAREHOUSE_CH_PORT": "9124"}
LAST_STAGE = 10


@dataclass
class StepResult:
    name: str
    ok: bool | None  # None — шаг ещё не появился на этом этапе
    seconds: float
    note: str = ""


def _exe(name: str) -> str:
    # На Windows pnpm и uv — .cmd/.exe: без which subprocess их не найдёт.
    path = shutil.which(name)
    if path is None:
        raise SystemExit(f"verify: `{name}` not found in PATH")
    return path


def _run(
    cmd: Sequence[str], cwd: Path, env: dict[str, str] | None = None, *, quiet: bool = False
) -> tuple[int, str]:
    print(f"\n$ {' '.join(cmd)}   (in {cwd.relative_to(ROOT) if cwd != ROOT else '.'})", flush=True)
    completed = subprocess.run(  # noqa: S603 — команды заданы здесь, не пользователем
        cmd,
        cwd=cwd,
        env={**os.environ, **(env or {})},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if not quiet or completed.returncode != 0:
        print(completed.stdout, end="", flush=True)
    return completed.returncode, completed.stdout


def _timed(name: str, step: Callable[[], tuple[bool, str]]) -> StepResult:
    started = time.perf_counter()
    ok, note = step()
    return StepResult(name, ok, time.perf_counter() - started, note)


def backend_tests(up_to: int, database_url: str, env: dict[str, str]) -> tuple[bool, str]:
    markers = " or ".join(f"stage_{n}" for n in range(up_to + 1))
    code, out = _run(
        [_exe("uv"), "run", "pytest", "-m", markers, "-q", "-p", "no:cacheprovider"],
        BACKEND,
        {"TEST_DATABASE_URL": database_url, "PYTHONUTF8": "1", **env},
    )
    summary = next(
        (line for line in reversed(out.splitlines()) if " in " in line and "=" not in line), ""
    )
    return code == 0, summary.strip()


def frontend_tags() -> tuple[bool, str]:
    # У vitest нет маркеров: этап — тег [stageN] в имени describe. Тест без тега
    # молча выпал бы из отбора ниже, поэтому сначала проверяем, что теги есть у всех.
    code, out = _run([_exe("pnpm"), "exec", "vitest", "list", "--json"], FRONTEND, quiet=True)
    if code != 0:
        return False, "vitest list failed"
    start = out.find("[")
    tests = json.loads(out[start:]) if start >= 0 else []
    tags = tuple(f"[stage{n}]" for n in range(LAST_STAGE + 1))
    untagged = [t["name"] for t in tests if not any(tag in t["name"] for tag in tags)]
    if untagged:
        print("tests without a [stageN] tag:\n  " + "\n  ".join(untagged))
        return False, f"{len(untagged)} test(s) without a [stageN] tag"
    # it.each vitest показывает одним именем, поэтому имён меньше, чем тестов.
    return True, f"{len(tests)} имён тестов, у всех есть тег"


def frontend_tests(up_to: int) -> tuple[bool, str]:
    pattern = r"\[stage(" + "|".join(str(n) for n in range(up_to + 1)) + r")\]"
    # vitest — через node, а не pnpm: на Windows pnpm — это .cmd, и cmd.exe режет
    # аргумент по `|` из шаблона, как конвейер.
    vitest = FRONTEND / "node_modules" / "vitest" / "vitest.mjs"
    code, out = _run([_exe("node"), str(vitest), "run", "-t", pattern], FRONTEND)
    summary = next((line for line in out.splitlines() if line.strip().startswith("Tests")), "")
    return code == 0, " ".join(summary.split())


# Проверки целостности: каждая должна вернуть ноль строк. Внешние ключи база держит
# сама, поэтому здесь — то, чего ключом не выразить: роли, состав команд, следы писем.
INTEGRITY_CHECKS: tuple[tuple[str, str], ...] = (
    (
        # Владелец сразу после заведения компании ещё `invited` — это нормально;
        # нарушение — когда владельцев не осталось вовсе или все отключены.
        "компания без владельца",
        """
        select c.id from company c
        where c.status = 'active' and not exists (
            select 1 from users u
            where u.company_id = c.id and u.role = 'owner'
              and u.status <> 'disabled' and u.disabled_at is null
        )
        """,
    ),
    (
        "участник команды из другой компании",
        """
        select tm.team_id, tm.user_id from team_member tm
        join team t on t.id = tm.team_id
        join users u on u.id = tm.user_id
        where tm.company_id <> t.company_id or u.company_id <> t.company_id
        """,
    ),
    (
        "одобряющий не состоит в команде",
        """
        select ta.team_id, ta.user_id from team_approver ta
        where not exists (
            select 1 from team_member tm
            where tm.team_id = ta.team_id and tm.user_id = ta.user_id
        )
        """,
    ),
    (
        "одобряющий без права одобрять (продакт или отключённый)",
        """
        select ta.team_id, ta.user_id from team_approver ta
        join users u on u.id = ta.user_id
        where u.role = 'product' or u.disabled_at is not null
        """,
    ),
    (
        "сессия или токен без пользователя",
        """
        select s.id, null::uuid as token_id from auth_session s
        where not exists (select 1 from users u where u.id = s.user_id)
        union all
        select null::uuid, e.id from email_token e
        where not exists (select 1 from users u where u.id = e.user_id)
        """,
    ),
    (
        "письмо отправлено без отметки времени",
        "select id from notification where status = 'sent' and sent_at is null",
    ),
    (
        "письмо и его токен из разных компаний",
        """
        select n.id from notification n
        join email_token e on e.id = n.email_token_id
        where e.company_id <> n.company_id or e.user_id <> n.user_id
        """,
    ),
    (
        # Подписывают документ, который больше не меняется (правило 15.2).
        "решение по незамороженной версии плана",
        """
        select a.id from approval a
        join test_plan_version v on v.id = a.plan_version_id
        where v.frozen_at is null
        """,
    ),
    (
        "автор проверил собственный тест",
        """
        select a.id from approval a
        join test t on t.id = a.test_id
        where a.reviewer_id = t.author_id
        """,
    ),
    (
        # С этапа 6 действующая версия — поле теста, а не последняя: последней
        # может оказаться просьба об изменении, которую ещё не подписали.
        "тест после одобрения без действующей версии плана",
        """
        select t.id from test t
        where t.status not in ('backlog', 'design', 'design_returned', 'design_review')
          and t.approved_version_id is null
        """,
    ),
    (
        "под действующей версией плана нет подписи",
        """
        select t.id from test t
        where t.approved_version_id is not null and not exists (
            select 1 from approval a
            where a.test_id = t.id and a.plan_version_id = t.approved_version_id
              and a.kind in ('design', 'plan_change') and a.decision = 'approved'
        )
        """,
    ),
    (
        "запущенный тест без дат или с остановкой не позже запуска",
        """
        select t.id from test t
        where t.status in ('running', 'stopped_early', 'analysis_due')
          and (t.started_on is null or t.planned_stop is null
               or t.planned_stop <= t.started_on)
        """,
    ),
    (
        # Пока просьба ждёт, тест держит свой статус (решение основателя 2026-12-18).
        "открытая просьба об изменении у теста, который не одобрен и не идёт",
        """
        select c.id from plan_change c
        join test t on t.id = c.test_id
        where c.status = 'pending' and t.status not in ('approved', 'running')
        """,
    ),
    (
        "просьба об изменении: закрыта без времени или открыта со временем закрытия",
        """
        select id from plan_change
        where (status = 'pending') = (closed_at is not null)
        """,
    ),
    (
        "просьба об изменении и тест из разных компаний",
        """
        select c.id from plan_change c
        join test t on t.id = c.test_id
        where c.company_id <> t.company_id
        """,
    ),
    (
        # Анализ идёт строго по одобренному плану: другой версии у прогона нет.
        # Исключение — прогоны до «Продлить» (ADR-0008): тест тот же, план новый.
        "прогон анализа не по действующей версии плана или из другой компании",
        """
        select r.id from analysis_run r
        join test t on t.id = r.test_id
        where r.company_id <> t.company_id
           or (r.plan_version_id <> t.approved_version_id
               and not exists (select 1 from test_decision d
                               where d.test_id = t.id and d.kind = 'extend'
                                 and d.created_at > r.created_at))
        """,
    ),
    (
        "прогон анализа у теста, который ещё не остановлен",
        """
        select r.id from analysis_run r
        join test t on t.id = r.test_id
        where t.status in ('backlog', 'design', 'design_returned', 'design_review',
                           'approved', 'running')
          and not exists (select 1 from test_decision d
                          where d.test_id = t.id and d.kind = 'extend'
                            and d.created_at > r.created_at)
        """,
    ),
    (
        # Правило 15.5: отклонение выполняется только после подтверждения. Проверка
        # из чата (этап 8) вывода не даёт и подтверждения не ждёт — её не считаем.
        "отклонения ушли в расчёт без подтверждения",
        """
        select id from analysis_run
        where purpose = 'analysis'
          and jsonb_array_length(deviations) > 0 and confirmed_by is null
          and status in ('queued', 'running', 'waiting_answer', 'done', 'failed')
        """,
    ),
    (
        "отклонения подтвердил автор теста",
        """
        select r.id from analysis_run r
        join test t on t.id = r.test_id
        where r.confirmed_by = t.author_id
        """,
    ),
    (
        "прогон анализа: закончен без времени или со временем, но не закончен",
        """
        select id from analysis_run
        where (status in ('done', 'failed', 'cancelled')) = (finished_at is null)
        """,
    ),
    # --- этап 8: вывод и решение ---
    (
        # Подписывают числа анализа, а не проверку по просьбе и не незаконченный прогон.
        "вывод одобрен под проверкой или незаконченным прогоном",
        """
        select a.id from approval a
        join analysis_run r on r.id = a.analysis_run_id
        where a.kind = 'conclusion' and (r.purpose <> 'analysis' or r.status <> 'done')
        """,
    ),
    (
        "тест «Вывод готов» или «Решение» без одобренного вывода",
        """
        select t.id from test t
        where t.status in ('concluded', 'decided')
          and not exists (select 1 from approval a
                          where a.test_id = t.id and a.kind = 'conclusion'
                            and a.decision = 'approved')
        """,
    ),
    (
        # Решение недоступно до одобрения вывода (ТЗ 17.10) — и по тому же прогону.
        "решение по прогону, вывод которого не одобрен",
        """
        select d.id from test_decision d
        where not exists (select 1 from approval a
                          where a.analysis_run_id = d.analysis_run_id
                            and a.kind = 'conclusion' and a.decision = 'approved')
        """,
    ),
    (
        "«Решение» без окончательного решения или окончательное решение у другого статуса",
        """
        select t.id from test t
        where (t.status = 'decided') <> exists (
            select 1 from test_decision d
            where d.test_id = t.id and d.kind in ('ship', 'no_ship'))
        """,
    ),
    (
        "«Продлить» с просьбой об изменении другого теста",
        """
        select d.id from test_decision d
        join plan_change c on c.id = d.plan_change_id
        where c.test_id <> d.test_id or c.company_id <> d.company_id
        """,
    ),
    (
        "проверка по просьбе не от анализа",
        """
        select r.id from analysis_run r
        join analysis_run p on p.id = r.parent_run_id
        where r.purpose = 'check' and p.purpose <> 'analysis'
        """,
    ),
    # Этап 9: письма не выходят за компанию и уходят тем, кому по ним действовать.
    (
        "письмо человеку из другой компании",
        """
        select n.id from notification n
        join users u on u.id = n.user_id
        where u.company_id <> n.company_id
        """,
    ),
    (
        "письмо о тесте другой компании",
        """
        select n.id from notification n
        join test t on t.id = (n.payload->>'test_id')::uuid
        where n.payload ? 'test_id' and t.company_id <> n.company_id
        """,
    ),
    (
        "«Метрике нужна проверка» не аналитику или о метрике другой компании",
        """
        select n.id from notification n
        join users u on u.id = n.user_id
        left join metric m on m.id = (n.payload->>'metric_id')::uuid
        where n.kind = 'metric_check_needed'
          and (u.role <> 'analyst' or m.id is null or m.company_id <> n.company_id)
        """,
    ),
)


def db_integrity(database_url: str) -> tuple[bool, str]:
    import psycopg

    broken: list[str] = []
    try:
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            for name, sql in INTEGRITY_CHECKS:
                cursor.execute(sql)
                rows = cursor.fetchall()
                if rows:
                    broken.append(f"{name}: {len(rows)}")
                    print(f"целостность нарушена — {name}: {rows[:5]}")
    except psycopg.Error as error:
        return False, str(error).splitlines()[0]
    if broken:
        return False, "; ".join(broken)
    return True, f"{len(INTEGRITY_CHECKS)} проверок, нарушений нет"


def e2e_url(database_url: str) -> str:
    """Своя база для сквозных: pytest работает в verdict_test и чистит её за собой."""
    parts = urlsplit(database_url)
    return urlunsplit(parts._replace(path="/verdict"))


def e2e_tests(up_to: int, database_url: str, mail_env: dict[str, str]) -> tuple[bool, str]:
    # Превью отдаёт собранный фронт, поэтому сборка — часть шага.
    code, _ = _run([_exe("pnpm"), "build"], FRONTEND, quiet=True)
    if code != 0:
        return False, "сборка фронта не прошла"

    grep = "|".join(f"@stage{n}" for n in range(up_to + 1))
    # Playwright — через node, а не pnpm: на Windows pnpm — это .cmd, и cmd.exe
    # принял бы `|` из шаблона за конвейер (как и с vitest выше).
    cli = FRONTEND / "node_modules" / "@playwright" / "test" / "cli.js"
    code, out = _run(
        [_exe("node"), str(cli), "test", "--grep", grep],
        FRONTEND,
        {
            "E2E_DATABASE_URL": database_url,
            "CI": "1",
            # Витрина клиента для сценария этапа 2: в CI её порт задан в окружении,
            # локально — тот, что отдаёт compose.
            "E2E_WAREHOUSE_PG_PORT": os.environ.get(
                "TEST_WAREHOUSE_PG_PORT", COMPOSE_TEST_WAREHOUSE["TEST_WAREHOUSE_PG_PORT"]
            ),
            **mail_env,
        },
    )
    tail = (line.strip() for line in reversed(out.splitlines()))
    summary = next((line for line in tail if " passed" in line or " failed" in line), "")
    return code == 0, summary


def compose(*args: str) -> int:
    code, _ = _run([_exe("docker"), "compose", "-f", str(COMPOSE_TEST), *args], ROOT)
    return code


def git_commit() -> str:
    code, out = _run([_exe("git"), "rev-parse", "--short", "HEAD"], ROOT, quiet=True)
    return out.strip() if code == 0 else "?"


def report(results: list[StepResult], up_to: int, commit: str, total: float) -> str:
    mark = {True: "✅", False: "❌", None: "—"}
    passed = all(r.ok is not False for r in results)
    lines = [
        f"### verify --up-to {up_to} — {'зелёный' if passed else 'КРАСНЫЙ'}",
        "",
        f"Дата: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC · коммит `{commit}` · время {total:.0f} с",
        "",
        "| Шаг | Итог | Время | Подробности |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {r.name} | {mark[r.ok]} | {r.seconds:.1f} с | {r.note.replace('|', '/')} |"
        for r in results
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="verify")
    parser.add_argument("--up-to", type=int, required=True, choices=range(LAST_STAGE + 1))
    parser.add_argument("--database-url", default=os.environ.get("TEST_DATABASE_URL"))
    parser.add_argument("--report", type=Path, help="записать отчёт в файл (Markdown)")
    parser.add_argument("--keep", action="store_true", help="не убирать окружение после прогона")
    args = parser.parse_args(argv)

    started = time.perf_counter()
    results: list[StepResult] = []
    own_env = args.database_url is None
    database_url = args.database_url or COMPOSE_TEST_DB
    # Своё окружение — свой Mailpit; с чужой базой адреса приходят из окружения (CI).
    mail_env = dict(COMPOSE_TEST_MAIL) if own_env else {}
    warehouse_env = dict(COMPOSE_TEST_WAREHOUSE) if own_env else {}

    if own_env:
        if not COMPOSE_TEST.exists():
            raise SystemExit(f"verify: {COMPOSE_TEST} not found; pass --database-url")
        env = _timed(
            "Чистое окружение (Docker)",
            lambda: (compose("up", "-d", "--wait") == 0, "deploy/compose.test.yml"),
        )
        results.append(env)
        if not env.ok:
            print(report(results, args.up_to, git_commit(), time.perf_counter() - started))
            return 1

    try:
        results.append(
            _timed(
                "Бэкенд: pytest stage_0…N (в т. ч. миграции вверх/вниз)",
                lambda: backend_tests(args.up_to, database_url, warehouse_env),
            )
        )
        results.append(_timed("Фронт: у всех тестов есть [stageN]", frontend_tags))
        results.append(_timed("Фронт: Vitest [stage0…N]", lambda: frontend_tests(args.up_to)))
        if args.up_to >= 1:
            # Сквозные тесты сами поднимают API, воркер и собранный фронт; им нужен
            # Mailpit (письма) и собранная сборка фронта.
            results.append(
                _timed(
                    "Сквозные сценарии (Playwright)",
                    lambda: e2e_tests(args.up_to, e2e_url(database_url), mail_env),
                )
            )
            results.append(_timed("Целостность базы", lambda: db_integrity(e2e_url(database_url))))
        else:
            # Шаги ТЗ 17.1, которых на этапе 0 ещё нет: показываем, чтобы их отсутствие было видно.
            results.append(StepResult("Сквозные сценарии (Playwright)", None, 0, "с этапа 1"))
            results.append(StepResult("Целостность базы", None, 0, "с этапа 1"))
    finally:
        if own_env and not args.keep:
            compose("down", "-v")

    text = report(results, args.up_to, git_commit(), time.perf_counter() - started)
    print("\n" + text)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    return 0 if all(r.ok is not False for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
