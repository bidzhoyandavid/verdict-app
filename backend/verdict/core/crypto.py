"""Шифрование секретов подключений (tech-spec 4, D7).

Ключи — в `ENCRYPTION_KEYS`, через запятую: первый шифрует, остальные только
расшифровывают. Так ключ меняется без простоя: новый ставится первым, старый
остаётся в списке, пока все записи не перешифрованы.

Ключ Fernet — 32 байта в urlsafe base64 (44 символа). Сгенерировать:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from verdict.config import PLACEHOLDER_SECRETS, Settings


class EncryptionKeyError(RuntimeError):
    """Ключей шифрования нет или они непригодны: секреты писать некуда."""


class SecretCipher:
    """Шифрует и расшифровывает секреты подключений. Возвращает строку, а не bytes."""

    def __init__(self, keys: list[str]) -> None:
        self._fernet = MultiFernet([Fernet(key) for key in keys])

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as error:
            # Ключ сменили, не оставив прежний в списке, либо запись повреждена.
            raise EncryptionKeyError("секрет не расшифровывается текущими ключами") from error


def parse_keys(raw: str) -> list[str]:
    keys = [key.strip() for key in raw.split(",") if key.strip()]
    if not keys or any(key in PLACEHOLDER_SECRETS for key in keys):
        raise EncryptionKeyError("ENCRYPTION_KEYS: нужен хотя бы один настоящий ключ Fernet")
    return keys


@lru_cache(maxsize=4)
def _cipher(raw: str) -> SecretCipher:
    try:
        return SecretCipher(parse_keys(raw))
    except ValueError as error:
        # Fernet падает ValueError на ключе неверной длины или не base64.
        raise EncryptionKeyError(f"ENCRYPTION_KEYS: непригодный ключ ({error})") from error


def cipher(settings: Settings) -> SecretCipher:
    """Шифровальщик для текущих настроек. Кешируется: разбор ключей — на каждый вызов иначе."""
    return _cipher(settings.encryption_keys.get_secret_value())
