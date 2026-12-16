from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from verdict.modules.auth.security import PASSWORD_MAX_LENGTH
from verdict.modules.org.models import Locale

# Длины ограничены и до сервиса: argon2 от мегабайтного «пароля» — дешёвая атака.
Password = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
Token = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Password


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str


class Me(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: str
    locale: Locale
    company: CompanyOut
    permissions: list[str]


class ProfileIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    locale: Locale | None = None


class PasswordChangeIn(BaseModel):
    current_password: str = Password
    new_password: str = Password


class PasswordForgotIn(BaseModel):
    email: str = Field(max_length=320)


class PasswordResetIn(BaseModel):
    token: str = Token
    password: str = Password


class InviteTokenIn(BaseModel):
    token: str = Token


class InviteOut(BaseModel):
    email: str
    name: str
    role: str
    locale: Locale
    company_name: str
    inviter_name: str | None
    team_names: list[str]
    expires_at: datetime


class InviteAcceptIn(BaseModel):
    token: str = Token
    name: str = Field(max_length=200)
    password: str = Password
    locale: Locale
