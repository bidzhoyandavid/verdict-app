"""Матрица прав — раздел 16 ТЗ. Единственный источник для бэкенда и фронта.

Здесь — права по роли. Права, зависящие от отношения к объекту («автор»,
«одобряющий команды, не автор»), проверяются функциями рядом, когда появятся
их объекты (этапы 4–8). Строки раздела 16 добавляются на этапе, где появляется
действие; тест прав генерируется из этой матрицы.
"""

from __future__ import annotations

from enum import StrEnum

from verdict.modules.org.models import Role


class Permission(StrEnum):
    VIEW_COMPANY_SETTINGS = "company.view"
    # «Приглашать, менять роли, отключать участников»
    MANAGE_MEMBERS = "members.manage"
    # «Создавать и менять команды, назначать одобряющих»
    MANAGE_TEAMS = "teams.manage"
    # «Менять контекст компании»
    EDIT_COMPANY_CONTEXT = "company.context.edit"
    # «Создавать и менять подключения к хранилищу»
    MANAGE_CONNECTIONS = "connections.manage"
    # «Подтверждать запрос выше лимита компании» (правило 15.1)
    CONFIRM_QUERY_COST = "query.confirm"
    # «Создавать и менять метрики, примеры запросов»
    MANAGE_CATALOG = "catalog.manage"
    # Та же строка, колонка «Продакт»: «Предлагать»
    PROPOSE_CATALOG = "catalog.propose"
    # «Отмечать SQL метрики / примера проверенным»
    VERIFY_CATALOG_SQL = "catalog.verify"
    # «Создавать тесты, вести дизайн»
    MANAGE_TESTS = "tests.manage"
    # «Смотреть тесты»: владелец — все команды, остальные — свои (фильтр в сервисе)
    VIEW_TESTS = "tests.view"
    # «Брать в работу, одобрять, возвращать дизайн и вывод»: «одобряющий команды,
    # не автор» проверяет `tests/review.py`
    REVIEW_TESTS = "tests.review"
    # «Отмечать запуск», «Изменить даты, остановить досрочно» — в чужом тесте.
    # В своём это может и продакт: «автор» проверяет `tests/launch.py`
    RUN_ANY_TEST = "tests.run_any"
    # «Запускать анализ строго по плану» — все три роли (этап 7).
    RUN_ANALYSIS = "analysis.run"
    # «Подтверждать SQL с отклонениями от плана» — проверяющий; у владельца в
    # разделе 16 прочерк. «Тот, кто проверял дизайн» проверяет `analysis/service.py`.
    CONFIRM_DEVIATIONS = "analysis.confirm_deviations"


_ALL = frozenset(Role)

MATRIX: dict[Permission, frozenset[Role]] = {
    # Настройки компании видят все; редактируют — по строкам ниже (screens-spec 0.1).
    Permission.VIEW_COMPANY_SETTINGS: _ALL,
    Permission.MANAGE_MEMBERS: frozenset({Role.OWNER}),
    Permission.MANAGE_TEAMS: frozenset({Role.OWNER}),
    Permission.EDIT_COMPANY_CONTEXT: frozenset({Role.OWNER, Role.ANALYST}),
    Permission.MANAGE_CONNECTIONS: frozenset({Role.OWNER, Role.ANALYST}),
    # Платит за запрос компания, поэтому подтверждает владелец или аналитик.
    Permission.CONFIRM_QUERY_COST: frozenset({Role.OWNER, Role.ANALYST}),
    Permission.MANAGE_CATALOG: frozenset({Role.OWNER, Role.ANALYST}),
    # Продакт только предлагает: подтверждает владелец или аналитик (раздел 16).
    Permission.PROPOSE_CATALOG: frozenset({Role.PRODUCT}),
    # «Проверено» — подпись аналитика под данными. У владельца в этой строке
    # раздела 16 прочерк: владелец-аналитик проходит по роли аналитика.
    Permission.VERIFY_CATALOG_SQL: frozenset({Role.ANALYST}),
    # «Создавать тесты, вести дизайн» — все три роли; «автор» проверяет сервис.
    Permission.MANAGE_TESTS: _ALL,
    Permission.VIEW_TESTS: _ALL,
    Permission.REVIEW_TESTS: frozenset({Role.OWNER, Role.ANALYST}),
    Permission.RUN_ANY_TEST: frozenset({Role.OWNER, Role.ANALYST}),
    Permission.RUN_ANALYSIS: _ALL,
    Permission.CONFIRM_DEVIATIONS: frozenset({Role.ANALYST}),
}

# Кого можно назначить одобряющим команды: «Брать в работу, одобрять» — аналитик,
# и владелец, если он одобряющий (раздел 16).
APPROVER_ROLES = frozenset({Role.OWNER, Role.ANALYST})


def can(role: Role | str, permission: Permission) -> bool:
    return Role(role) in MATRIX[permission]


def permissions_for(role: Role | str) -> list[Permission]:
    """Права роли — для ответа /me: фронт по ним прячет кнопки."""
    return [permission for permission in Permission if can(role, permission)]
