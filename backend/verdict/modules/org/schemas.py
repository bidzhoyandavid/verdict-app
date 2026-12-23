"""Схемы API компании, участников и команд (S2, S2b, контекст компании)."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from zoneinfo import available_timezones

from pydantic import BaseModel, Field, field_validator

from verdict.modules.org.models import Locale, Role

Name = Field(max_length=200)
# Контекст уходит в запрос к модели, поэтому длина ограничена и здесь.
ContextText = Field(default="", max_length=4000)


class MemberState(StrEnum):
    """Статус строки в таблице участников (S2), а не статус пользователя в базе."""

    ACTIVE = "active"
    INVITED = "invited"
    INVITE_EXPIRED = "invite_expired"
    DISABLED = "disabled"


class CompanyContext(BaseModel):
    """Контекст компании для ассистента (A6), по разделам.

    Разделы, а не одно поле: человеку видно, о чём ещё рассказать, а модели — где
    термины, а где правила. Все необязательные: заполняют постепенно.
    """

    business: str = ContextText
    audience: str = ContextText
    funnel: str = ContextText
    goals: str = ContextText
    glossary: str = ContextText
    data_notes: str = ContextText
    test_rules: str = ContextText
    seasonality: str = ContextText


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    timezone: str
    context: CompanyContext


class CompanyTimezoneIn(BaseModel):
    """По этому поясу считаются сутки тестов (правило 15.3)."""

    timezone: str = Field(max_length=64)

    @field_validator("timezone")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError("unknown timezone")
        return value


class MemberOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: Role
    locale: Locale
    state: MemberState
    team_ids: list[uuid.UUID]
    approver_team_ids: list[uuid.UUID]
    invite_expires_at: datetime | None = None


class MembersOut(BaseModel):
    members: list[MemberOut]


class InviteIn(BaseModel):
    """Окно «Пригласить» (S2b-2): список почт, одна роль, общие команды и язык письма."""

    emails: list[str] = Field(min_length=1, max_length=50)
    role: Role
    team_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    locale: Locale


class MemberUpdateIn(BaseModel):
    role: Role | None = None
    team_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class TeamOut(BaseModel):
    id: uuid.UUID
    name: str
    key: str
    description: str
    member_count: int
    approver_ids: list[uuid.UUID]


class TeamsOut(BaseModel):
    teams: list[TeamOut]


class TeamMemberOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: Role
    state: MemberState
    approves: bool


class TeamDetailOut(TeamOut):
    members: list[TeamMemberOut]


class TeamIn(BaseModel):
    name: str = Name
    # Пусто — сокращение подберёт сервис по названию.
    key: str = Field(default="", max_length=5)
    description: str = Field(default="", max_length=4000)
    approver_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class TeamUpdateIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    key: str | None = Field(default=None, max_length=5)
    description: str | None = Field(default=None, max_length=4000)
    approver_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class TeamMembersIn(BaseModel):
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
