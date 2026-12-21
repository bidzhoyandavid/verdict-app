"""Видимость теста для эндпоинтов: «Смотреть тесты» раздела 16.

Владелец видит тесты всех команд, аналитик и продакт — своих. Чужой тест —
«не найден», а не «нельзя»: о его существовании знать незачем.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends

from verdict.core.errors import NotFoundError
from verdict.modules.auth.deps import DbSession
from verdict.modules.auth.service import Principal
from verdict.modules.notify import service as notify
from verdict.modules.org import service as org
from verdict.modules.org.deps import requires
from verdict.modules.org.models import Role
from verdict.modules.org.permissions import Permission
from verdict.modules.tests import service
from verdict.modules.tests.models import Test

ViewTests = Annotated[Principal, Depends(requires(Permission.VIEW_TESTS))]


async def visible_team_ids(session: DbSession, principal: Principal) -> list[uuid.UUID] | None:
    """Команды, чьи тесты видит человек. `None` — все (владелец)."""
    if Role(principal.user.role) is Role.OWNER:
        return None
    return await org.team_ids_of(
        session, company_id=principal.user.company_id, user_id=principal.user.id
    )


async def visible_test(test_id: uuid.UUID, session: DbSession, principal: ViewTests) -> Test:
    test = await service.get_test(session, company_id=principal.user.company_id, test_id=test_id)
    # Автор и проверяющий видят свой тест и после ухода из команды: иначе
    # начатую работу им было бы нечем закончить.
    if principal.user.id in (test.author_id, test.reviewer_id):
        return test
    teams = await visible_team_ids(session, principal)
    if teams is not None and test.team_id not in teams:
        raise NotFoundError("test")
    return test


VisibleTest = Annotated[Test, Depends(visible_test)]


async def commit_and_notify(session: DbSession) -> None:
    """Сохранить и отправить письма. Порядок важен: воркер ищет строку письма в базе."""
    await session.commit()
    await notify.deliver_queued(session)
