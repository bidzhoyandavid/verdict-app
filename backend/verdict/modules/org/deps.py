"""Проверка прав на эндпоинте: `Depends(requires(Permission.MANAGE_MEMBERS))`.

Права — только из матрицы раздела 16 (`permissions.py`); руками роли нигде не
сравниваются.
"""

from __future__ import annotations

from collections.abc import Callable

from verdict.core.errors import ForbiddenError
from verdict.modules.auth.deps import CurrentUser
from verdict.modules.auth.service import Principal
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import Permission, can


def requires(permission: Permission) -> Callable[[Principal], Principal]:
    def check(principal: CurrentUser) -> Principal:
        if not can(Role(principal.user.role), permission):
            raise ForbiddenError()
        return principal

    return check


def requires_any(*permissions: Permission) -> Callable[[Principal], Principal]:
    """Доступ, если есть хоть одно право из перечисленных.

    Нужно там, где одно действие разрешено разным ролям по разным строкам
    раздела 16: метрику заводит владелец или аналитик, а продакт — предлагает.
    Что именно вышло, решает уже эндпоинт по `can(...)`; роли он не сравнивает.
    """

    def check(principal: CurrentUser) -> Principal:
        role = Role(principal.user.role)
        if not any(can(role, permission) for permission in permissions):
            raise ForbiddenError()
        return principal

    return check
