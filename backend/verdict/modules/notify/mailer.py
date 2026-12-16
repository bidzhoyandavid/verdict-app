"""Отправка письма: SMTP в проде и dev (Mailpit), память — в тестах.

Выбор — настройкой `MAIL_BACKEND`, как провайдер модели: тесты не должны
зависеть от того, поднят ли SMTP, а dev-окружение ловит письма Mailpit.
"""

from __future__ import annotations

import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Protocol

import aiosmtplib
import structlog

from verdict.config import Settings

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Letter:
    """Готовое письмо. `text` — для почтовиков без HTML и для чтения в Mailpit."""

    to_email: str
    to_name: str
    subject: str
    text: str
    html: str


class MailerError(Exception):
    """Почта недоступна. Задача воркера повторится, письмо останется pending."""


class Mailer(Protocol):
    async def send(self, letter: Letter) -> None: ...


def build_message(letter: Letter, mail_from: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = mail_from
    _, address = parseaddr(letter.to_email)
    message["To"] = formataddr((letter.to_name, address or letter.to_email))
    message["Subject"] = letter.subject
    message.set_content(letter.text)
    message.add_alternative(letter.html, subtype="html")
    return message


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def send(self, letter: Letter) -> None:
        settings = self._settings
        message = build_message(letter, settings.mail_from)
        password = settings.smtp_password.get_secret_value()
        try:
            await aiosmtplib.send(
                message,
                hostname=settings.smtp_host,
                port=settings.smtp_port,
                username=settings.smtp_user or None,
                password=password or None,
                # Mailpit и локальные релеи работают без шифрования; наружу —
                # STARTTLS, его предлагают и Brevo, и SES на 587.
                start_tls=settings.smtp_starttls or None,
                tls_context=ssl.create_default_context() if settings.smtp_starttls else None,
            )
        except (aiosmtplib.SMTPException, OSError) as exc:
            raise MailerError(str(exc)) from exc


@dataclass
class MemoryMailer:
    """Письма в памяти процесса — для тестов. Хранит последние отправленные."""

    sent: list[Letter] = field(default_factory=list)
    fail_with: str | None = None

    async def send(self, letter: Letter) -> None:
        if self.fail_with is not None:
            raise MailerError(self.fail_with)
        self.sent.append(letter)

    def clear(self) -> None:
        self.sent.clear()
        self.fail_with = None


# Один экземпляр на процесс: тест ставит задачу, а читает письма после воркера.
memory_mailer = MemoryMailer()


def get_mailer(settings: Settings) -> Mailer:
    if settings.mail_backend == "memory":
        return memory_mailer
    return SmtpMailer(settings)
