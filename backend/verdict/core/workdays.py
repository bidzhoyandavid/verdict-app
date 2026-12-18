"""Рабочие дни (правило 15.4: «2 рабочих дня никто не взял»).

Рабочие — с понедельника по пятницу. Праздников здесь нет: у компаний они
разные, а ошибка стоит одного напоминания, пришедшего в праздник.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

SATURDAY = 5


def add_working_days(start: datetime, days: int, *, zone: ZoneInfo) -> datetime:
    """Момент через `days` рабочих дней после `start`, в то же время суток.

    Отправленное в выходной отсчитывается с начала понедельника. Пояс важен:
    вечер воскресенья по UTC — уже понедельник в Москве.
    """
    if start.tzinfo is None:
        raise ValueError("start must be timezone-aware")
    moment = start.astimezone(zone)
    if moment.weekday() >= SATURDAY:
        monday = moment.date() + timedelta(days=7 - moment.weekday())
        moment = datetime.combine(monday, time.min, tzinfo=zone)
    left = days
    while left > 0:
        moment += timedelta(days=1)
        if moment.weekday() < SATURDAY:
            left -= 1
    return moment
