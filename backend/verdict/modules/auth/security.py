"""Пароли, токены, CSRF. Чистые функции без базы."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

# Параметры argon2id по умолчанию — профиль RFC 9106 с малой памятью (~50 мс).
_hasher = PasswordHasher()

# Хеш для несуществующей почты: проверка идёт столько же, сколько настоящая, и по
# времени ответа нельзя узнать, есть ли такой пользователь.
_DUMMY_HASH = _hasher.hash("verdict-dummy-password-0")

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 256


def password_is_strong(password: str) -> bool:
    """S1b: от 10 символов, есть буквы и цифры."""
    return (
        PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH
        and any(ch.isalpha() for ch in password)
        and any(ch.isdigit() for ch in password)
    )


async def hash_password(password: str) -> str:
    # argon2 держит процессор десятки миллисекунд — не в цикле событий.
    return await asyncio.to_thread(_hasher.hash, password)


@dataclass(frozen=True)
class PasswordCheck:
    ok: bool
    needs_rehash: bool = False


def _verify(password_hash: str | None, password: str) -> PasswordCheck:
    # «Неверный пароль» — только несовпадение или негодный хеш. Прочие ошибки
    # argon2 (например, не хватило памяти) — сбой сервера: выдать его за неверный
    # пароль значило бы засчитать человеку неудачную попытку и со временем
    # заблокировать вход (этап 9: так падали сквозные сценарии под нагрузкой).
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except (VerifyMismatchError, InvalidHashError):
        return PasswordCheck(ok=False)
    if password_hash is None:
        return PasswordCheck(ok=False)
    return PasswordCheck(ok=True, needs_rehash=_hasher.check_needs_rehash(password_hash))


async def verify_password(password_hash: str | None, password: str) -> PasswordCheck:
    """None вместо хеша — пользователя нет или пароль не задан; время то же."""
    return await asyncio.to_thread(_verify, password_hash, password)


def new_token() -> str:
    """256 бит случайности: перебор и угадывание исключены, соль не нужна."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def csrf_token(secret_key: str, session_token: str) -> str:
    """Двойной токен: значение выводится из сессии и известно только её владельцу.

    Чужой сайт не прочтёт cookie и не посчитает HMAC без ключа сервера, поэтому не
    сможет подставить заголовок X-CSRF-Token в подделанный запрос.
    """
    return hmac.new(secret_key.encode(), session_token.encode(), hashlib.sha256).hexdigest()


def csrf_matches(secret_key: str, session_token: str, header: str) -> bool:
    return hmac.compare_digest(csrf_token(secret_key, session_token), header)
