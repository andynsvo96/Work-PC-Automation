"""Local wall-clock recurrence for Automation Queue routines."""

import re
from datetime import datetime, time, timedelta


def normalize_routine_schedule(schedule):
    if not isinstance(schedule, dict):
        raise ValueError("Choose a daily or weekly routine.")
    frequency = schedule.get("frequency")
    if frequency not in ("daily", "weekly"):
        raise ValueError("Choose a daily or weekly routine.")
    clock = schedule.get("time")
    if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
        raise ValueError("Choose a time for the routine.")
    weekdays = schedule.get("weekdays") if frequency == "weekly" else list(range(1, 8))
    if not isinstance(weekdays, list) or not weekdays or any(
        type(day) is not int or not 1 <= day <= 7 for day in weekdays
    ):
        raise ValueError("Choose at least one valid day for the weekly routine.")
    return {"frequency": frequency, "time": clock, "weekdays": sorted(set(weekdays))}


def next_routine_occurrence(schedule, after):
    """Return the next selected wall-clock time strictly after the given time."""
    clock = time.fromisoformat(schedule["time"])
    for offset in range(8):
        day = after.date() + timedelta(days=offset)
        candidate = datetime.combine(day, clock)
        if day.isoweekday() in schedule["weekdays"] and candidate > after:
            return candidate


def routine_schedule_label(schedule):
    clock = time.fromisoformat(schedule["time"]).strftime("%I:%M %p").lstrip("0")
    if schedule["frequency"] == "daily":
        return f"Daily at {clock}"
    labels = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    days = ", ".join(labels[day - 1] for day in schedule["weekdays"])
    return f"{days} at {clock}"
