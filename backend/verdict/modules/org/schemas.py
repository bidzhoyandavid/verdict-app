"""Схемы API компании, участников и команд (S2, S2b, контекст компании)."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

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
    """Чем занимается компания и особенности данных — контекст ассистента (A6)."""

    business: str = ContextText
    data_notes: str = ContextText


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    context: CompanyContext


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
    description: str = Field(default="", max_length=4000)
    approver_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class TeamUpdateIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    approver_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class TeamMembersIn(BaseModel):
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
