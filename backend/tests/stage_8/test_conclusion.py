"""Одобрение и возврат вывода (S12; этап 8, шаг 4; R5, V7).

Контрольный набор ТЗ 17.10: проверяет тот же аналитик, что подписал план;
автор не одобряет; подпись — под конкретным прогоном; возврат ведёт к
повторному анализу, и тот снова приходит на проверку; «выкатывать» после
досрочной остановки — только явным подтверждением; письма автору; изоляция
компаний и права ролей.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import csrf
from tests.stage_4.conftest import sign_in
from tests.stage_5.test_review_api import Crew
from tests.stage_5.test_review_letters import read_letter, sent_to
from tests.stage_6.test_launch import load
from tests.stage_7.conftest import longer
from tests.stage_8.test_report import _done
from verdict.config import Settings
from verdict.modules.analysis.models import AnalysisRun
from verdict.modules.assistant import analysis as assistant_analysis
from verdict.modules.notify.mailer import MemoryMailer
from verdict.modules.notify.models import NotificationKind
from verdict.modules.tests import review
from verdict.modules.tests.models import ApprovalDecision, ApprovalKind
from verdict.modules.tests.models import TestStatus as Status

pytestmark = pytest.mark.stage_8


async def _reviewed(db: AsyncSession, crew: Crew, settings: Settings) -> AnalysisRun:
    await longer(db, crew)
    run = await _done(db, crew, settings)
    assert (await load(db, crew.scene)).status == Status.CONCLUSION_REVIEW
    return run


async def _approve(api: AsyncClient, crew: Crew, body: Mapping[str, object]) -> Response:
    return await api.post(f"{crew.url}/conclusion/approve", json=body, headers=csrf(api))


async def test_the_signer_approves_the_conclusion_and_the_author_hears(
    api: AsyncClient,
    db: AsyncSession,
    settings: Settings,
    mailer: MemoryMailer,
    analysable: Crew,
) -> None:
    scene = analysable.scene
    run = await _reviewed(db, analysable, settings)
    await sign_in(api, analysable.first)

    report = (await api.get(f"{analysable.url}/report")).json()
    assert report["review"]["can_decide"] is True
    assert [person["id"] for person in report["review"]["reviewers"]] == [str(scene.first_id)]

    response = await _approve(api, analysable, {"run_id": str(run.id), "comment": "Числа сходятся"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kind"] == "conclusion"
    assert body["decision"] == "approved"
    assert body["analysis_run_id"] == str(run.id)

    db.expire_all()
    assert (await load(db, scene)).status == Status.CONCLUDED
    assert await sent_to(db, scene, NotificationKind.CONCLUSION_APPROVED) == {scene.product_id}
    letter = await read_letter(db, scene, NotificationKind.CONCLUSION_APPROVED, mailer, settings)
    assert "Числа сходятся" in letter.text
    assert "выкатить, не выкатывать или продлить" in letter.text

    report = (await api.get(f"{analysable.url}/report")).json()
    assert report["review"]["can_decide"] is False
    [decision] = report["review"]["history"]
    assert decision["decision"] == "approved"
    assert decision["reviewer"]["id"] == str(scene.first_id)


async def test_only_the_signer_decides_and_never_the_author(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _reviewed(db, analysable, settings)
    body = {"run_id": str(run.id)}

    # Другой одобряющий команды: проверяет подписавший план, пока он в пуле.
    await sign_in(api, analysable.second)
    report = (await api.get(f"{analysable.url}/report")).json()
    assert report["review"]["can_decide"] is False
    response = await _approve(api, analysable, body)
    assert response.status_code == 403
    assert response.json()["code"] == "conclusion_not_reviewer"

    # Автор-продакт: права «одобрять вывод» у роли нет.
    await sign_in(api, analysable.product)
    assert (await _approve(api, analysable, body)).status_code == 403
    returned = await api.post(
        f"{analysable.url}/conclusion/return",
        json={**body, "comment": "?"},
        headers=csrf(api),
    )
    assert returned.status_code == 403

    # Чужая компания теста не видит вовсе.
    await sign_in(api, analysable.stranger)
    assert (await _approve(api, analysable, body)).status_code == 404
    # Аналитик другой команды — тоже.
    await sign_in(api, analysable.other_team)
    assert (await _approve(api, analysable, body)).status_code == 404

    assert (await load(db, analysable.scene)).status == Status.CONCLUSION_REVIEW


async def test_a_return_asks_a_question_and_the_next_analysis_comes_back(
    api: AsyncClient,
    db: AsyncSession,
    settings: Settings,
    mailer: MemoryMailer,
    analysable: Crew,
) -> None:
    scene = analysable.scene
    first = (await _reviewed(db, analysable, settings)).id
    await sign_in(api, analysable.first)

    empty = await api.post(
        f"{analysable.url}/conclusion/return",
        json={"run_id": str(first), "comment": ""},
        headers=csrf(api),
    )
    assert empty.status_code == 422
    question = "Почему без среза по платформе? Проверьте iOS отдельно."
    response = await api.post(
        f"{analysable.url}/conclusion/return",
        json={"run_id": str(first), "comment": question},
        headers=csrf(api),
    )
    assert response.status_code == 200, response.text
    db.expire_all()
    test = await load(db, scene)
    assert test.status == Status.CONCLUSION_RETURNED
    assert await sent_to(db, scene, NotificationKind.CONCLUSION_RETURNED) == {scene.product_id}
    letter = await read_letter(db, scene, NotificationKind.CONCLUSION_RETURNED, mailer, settings)
    assert question in letter.text

    # Вопрос видит ассистент на S11a: на него отвечает повторный анализ.
    state = await assistant_analysis.prompt_state(db, test=test)
    assert state["returned_question"] == question

    second = (await _done(db, analysable, settings)).id
    assert second != first
    db.expire_all()
    assert (await load(db, scene)).status == Status.CONCLUSION_REVIEW

    # Подпись — под числами на экране: старый прогон уже не подписать.
    stale = await _approve(api, analysable, {"run_id": str(first)})
    assert stale.status_code == 409
    assert stale.json()["code"] == "conclusion_stale"
    fresh = await _approve(api, analysable, {"run_id": str(second)})
    assert fresh.status_code == 200

    approvals = [
        item
        for item in await review.list_approvals(
            db, company_id=scene.company_id, test_id=scene.test_id
        )
        if item.kind == ApprovalKind.CONCLUSION
    ]
    assert [(item.decision, item.analysis_run_id) for item in approvals] == [
        (ApprovalDecision.APPROVED, second),
        (ApprovalDecision.RETURNED, first),
    ]


async def test_shipping_after_an_early_stop_needs_an_explicit_confirmation(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _reviewed(db, analysable, settings)
    # Вердикт задаётся руками: здесь проверяется правило, а не статистика.
    run.results = {
        **run.results,
        "verdict": {**run.results["verdict"], "code": "ship", "caveats": ["stopped_early"]},
    }
    await db.commit()
    await sign_in(api, analysable.first)

    report = (await api.get(f"{analysable.url}/report")).json()
    assert report["review"]["needs_early_confirmation"] is True
    refused = await _approve(api, analysable, {"run_id": str(run.id)})
    assert refused.status_code == 409
    assert refused.json()["code"] == "conclusion_early_ship"

    confirmed = await _approve(api, analysable, {"run_id": str(run.id), "confirm_early_ship": True})
    assert confirmed.status_code == 200


async def test_no_conclusion_to_decide_before_the_analysis(
    api: AsyncClient, db: AsyncSession, settings: Settings, analysable: Crew
) -> None:
    run = await _reviewed(db, analysable, settings)
    await sign_in(api, analysable.first)
    assert (await _approve(api, analysable, {"run_id": str(run.id)})).status_code == 200
    # Второй раз — вывод уже не на проверке.
    again = await _approve(api, analysable, {"run_id": str(run.id)})
    assert again.status_code == 409
    assert again.json()["code"] == "conclusion_not_in_review"
