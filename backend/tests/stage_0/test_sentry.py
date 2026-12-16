from __future__ import annotations

from typing import Any

import pytest

from verdict.config import Settings
from verdict.core.sentry import init_sentry, scrub, scrub_event

pytestmark = pytest.mark.stage_0


def test_disabled_without_dsn() -> None:
    assert init_sentry(Settings(_env_file=None, sentry_dsn=""), component="api") is False


@pytest.mark.parametrize(
    ("raw", "leaked"),
    [
        ("invite failed for anna@example.com", "anna@example.com"),
        ("GET /accept?token=abc123def", "abc123def"),
        ("password: hunter2", "hunter2"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi"),
        ("provider error sk-ant-api03-SECRETKEY", "sk-ant-api03-SECRETKEY"),
    ],
)
def test_scrub_removes_sensitive(raw: str, leaked: str) -> None:
    assert leaked not in scrub(raw)


def test_scrub_event_cleans_request_and_frames() -> None:
    event: dict[str, Any] = {
        "message": "user anna@example.com",
        "user": {"email": "anna@example.com"},
        "request": {
            "headers": {"Authorization": "Bearer x", "Cookie": "s=1", "User-Agent": "ua"},
            "query_string": "token=abc",
            "data": {"password": "hunter2"},
        },
        "exception": {
            "values": [
                {
                    "value": "token=abc",
                    "stacktrace": {"frames": [{"function": "f", "vars": {"row": "secret"}}]},
                }
            ]
        },
        "extra": {"note": "contact anna@example.com"},
    }

    cleaned = scrub_event(event)

    assert "user" not in cleaned
    assert cleaned["request"]["headers"]["Authorization"] == "<removed>"
    assert cleaned["request"]["headers"]["Cookie"] == "<removed>"
    assert cleaned["request"]["headers"]["User-Agent"] == "ua"
    assert "query_string" not in cleaned["request"]
    assert "data" not in cleaned["request"]
    assert "vars" not in cleaned["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert "abc" not in cleaned["exception"]["values"][0]["value"]
    assert "anna@example.com" not in str(cleaned)
