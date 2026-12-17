"""Шифрование секретов подключений (D7, tech-spec 4)."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from verdict.config import Settings
from verdict.core.crypto import EncryptionKeyError, SecretCipher, cipher, parse_keys

pytestmark = pytest.mark.stage_2


def _settings(keys: str) -> Settings:
    return Settings(encryption_keys=SecretStr(keys))


def test_roundtrip() -> None:
    secret = SecretCipher([Fernet.generate_key().decode()])
    assert secret.decrypt(secret.encrypt("p@ssw0rd")) == "p@ssw0rd"


def test_ciphertext_differs_from_plaintext() -> None:
    secret = SecretCipher([Fernet.generate_key().decode()])
    token = secret.encrypt("p@ssw0rd")
    assert "p@ssw0rd" not in token


def test_key_rotation_reads_old_and_writes_new() -> None:
    old_key, new_key = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    written_by_old = SecretCipher([old_key]).encrypt("p@ssw0rd")

    rotated = SecretCipher([new_key, old_key])
    assert rotated.decrypt(written_by_old) == "p@ssw0rd"
    # Новый ключ — первый: записанное сейчас прежним ключом уже не читается.
    assert SecretCipher([old_key]).decrypt(written_by_old) == "p@ssw0rd"
    with pytest.raises(EncryptionKeyError):
        SecretCipher([old_key]).decrypt(rotated.encrypt("p@ssw0rd"))


def test_placeholder_key_refused() -> None:
    with pytest.raises(EncryptionKeyError):
        parse_keys("change-me")
    with pytest.raises(EncryptionKeyError):
        parse_keys("  ")


def test_broken_key_refused() -> None:
    with pytest.raises(EncryptionKeyError):
        cipher(_settings("not-a-fernet-key"))


def test_keys_from_settings_are_split_by_comma() -> None:
    first, second = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    assert parse_keys(f"{first}, {second}") == [first, second]
