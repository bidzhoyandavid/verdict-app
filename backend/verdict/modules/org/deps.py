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
