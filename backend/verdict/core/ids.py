"""UUID v7 (tech-spec 6): упорядочены по времени — вставки идут в конец индекса."""

from __future__ import annotations

import uuid

from uuid_utils import compat


def new_id() -> uuid.UUID:
    # compat возвращает stdlib-UUID: его понимают SQLAlchemy, Pydantic и psycopg.
    return compat.uuid7()
