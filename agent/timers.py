"""Timers and reminders. Saved in data/timers.json, so they survive a restart.

The tools here only write them down. The voice server (voice/alerts.py) says them aloud when they are
due, so it has to be running then; anything missed is said when it next starts.
"""

import json
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from strands import tool

import home_settings

FILE = Path(__file__).resolve().parent / "data" / "timers.json"
MAX_ITEMS = 50
FORGET_S = 24 * 3600  # don't announce something this long after it was due
LATE_S = 120  # say when it was due if it is this late
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
REPEATS = {"daily": "every day", "weekdays": "every weekday", "weekly": "every week"}
_lock = threading.RLock()
AWAY = ("Telegram", "Phone")  # places that aren't in the home, or may not be (voice/away.py)
chat = ""  # whose request it is, if it came from one of those
here = ""  # the name of the Echo the current request came from, set by the voice server


# ---- saved list ----

def load() -> list[dict]:
    with _lock:
        try:
            return json.loads(FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []


def _save(items: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    temporary.replace(FILE)


def _add(item: dict) -> bool:
    with _lock:
        items = load()
        if len(items) >= MAX_ITEMS:
            return False
        if chat:
            item["chat"], item["via"] = chat, here  # it is sent there too
        item["id"] = max((i["id"] for i in items), default=0) + 1
        _save(items + [item])
        return True


def due(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    return sorted((i for i in load() if i["at"] <= now), key=lambda i: i["at"])


def mark(item: dict, how: str) -> None:
    """How one that was set away from home went: "there" if it was sent there, or "home" if it can only be said at home."""
    with _lock:
        items = load()
        for i in items:
            if (i["id"], i["at"]) == (item["id"], item["at"]):
                i["sent"] = how
        _save(items)


def finished(ids: set[int], now: float | None = None) -> None:
    """These were said aloud: drop them, or move a repeating one to its next time."""
    now = time.time() if now is None else now
    with _lock:
        kept = []
        for item in load():
            if item["id"] in ids:
                if not item.get("repeat"):
                    continue
                item["at"] = _next(item["at"], item["repeat"], now)
                item.pop("sent", None)
            kept.append(item)
        _save(kept)


def _next(at: float, repeat: str, now: float) -> float:
    when = datetime.fromtimestamp(at)  # local clock time, so 7 AM stays 7 AM when the clocks change
    while when.timestamp() <= now or (repeat == "weekdays" and when.weekday() > 4):
        when += timedelta(days=7 if repeat == "weekly" else 1)
    return when.timestamp()


# ---- wording ----

def clock(when: datetime) -> str:
    return f"{when:%H:%M}" if home_settings.CLOCK_24 else f"{when.hour % 12 or 12}:{when:%M} {when:%p}"


def day_name(day: date, today: date | None = None) -> str:
    away = (day - (today or date.today())).days
    if away in (0, 1):
        return ("today", "tomorrow")[away]
    return f"{day:%A}" if 1 < away < 7 else f"{day:%A, %B} {day.day}"


def length(seconds: float) -> str:
    seconds = round(seconds)
    parts = [(seconds // 3600, "hour"), (seconds % 3600 // 60, "minute"), (seconds % 60, "second")]
    return " and ".join(f"{n} {unit}{'s' * (n != 1)}" for n, unit in parts if n) or "0 seconds"


def title(item: dict) -> str:
    size = length(item["seconds"]).replace("s ", " ").removesuffix("s")
    return f"{size} {item['text']} timer".replace("  ", " ")


def announcement(item: dict, now: float | None = None) -> str:
    now = time.time() if now is None else now
    text = f"Your {title(item)} is done." if item["kind"] == "timer" else f"Here's your reminder: {item['text']}."
    if now - item["at"] > LATE_S:
        when = datetime.fromtimestamp(item["at"])
        day = "" if when.date() == datetime.fromtimestamp(now).date() else " yesterday"
        text += f" It was due at {clock(when)}{day}."
    return text


def parse_day(text: str, today: date | None = None) -> date:
    """'today', 'tomorrow', a weekday or 2026-12-31. A weekday means the next one, today included."""
    today, text = today or date.today(), text.strip().lower().removeprefix("next ").removeprefix("this ")
    if text in ("", "today", "tonight"):
        return today
    if text == "tomorrow":
        return today + timedelta(days=1)
    if text in DAYS:
        return today + timedelta(days=(DAYS.index(text) - today.weekday()) % 7)
    return date.fromisoformat(text)


# ---- tools ----

@tool
def set_timer(hours: float = 0, minutes: float = 0, seconds: float = 0, label: str = "") -> str:
    """Start a countdown timer that is announced aloud. Use it for "in 10 minutes" with nothing to be reminded of.

    Args:
        hours: Hours to count down
        minutes: Minutes to count down
        seconds: Seconds to count down
        label: What it is for, in a word or two, e.g. "pasta". Leave empty if the user didn't say.
    """
    total = hours * 3600 + minutes * 60 + seconds
    if not 1 <= total <= 24 * 3600:
        return "Refused: a timer must be between 1 second and 24 hours. Use set_reminder for anything longer."
    label = label.strip().removesuffix("timer").strip()[:60]
    item = {"kind": "timer", "text": label, "seconds": total, "at": time.time() + total, "repeat": "", "echo": here}
    return f"Started: {title(item)}." if _add(item) else "Refused: there are too many timers already."


@tool
def set_reminder(text: str, time_24h: str = "", day: str = "", in_minutes: float = 0, repeat: str = "") -> str:
    """Set a reminder that is said aloud at a time. The result says when it is for: tell the user that time.

    Give either time_24h (and day, if the user named one) or in_minutes. If the user gave no time at all, ask for one.

    Args:
        text: What to say, as it should be heard by the user, e.g. "take out the trash" or "call your mom"
        time_24h: Clock time as HH:MM in 24-hour form, e.g. "07:30" or "19:00"
        day: "today", "tomorrow", a weekday like "friday", or a date as YYYY-MM-DD. Leave empty for the next time that
            clock time comes round.
        in_minutes: Minutes from now, for "in an hour" or "in 20 minutes"
        repeat: "daily", "weekdays" or "weekly" if it should repeat, otherwise empty
    """
    text, repeat, now = text.strip().rstrip(".")[:300], repeat.strip().lower(), datetime.now()
    if not text:
        return "Refused: say what the reminder is about."
    if repeat and repeat not in REPEATS:
        return "Refused: repeat must be daily, weekdays, weekly or empty."
    if in_minutes:
        when = now + timedelta(minutes=in_minutes)
    else:
        try:
            clock_time = datetime.strptime(time_24h.strip(), "%H:%M").time()
            when = datetime.combine(parse_day(day, now.date()), clock_time)
        except ValueError:
            return "Refused: give time_24h as HH:MM, and day as today, tomorrow, a weekday or YYYY-MM-DD."
        if when <= now and (not day.strip() or repeat):
            when += timedelta(days=1)
        elif when <= now and day.strip().lower().split()[-1] in DAYS:
            when += timedelta(days=7)
        if repeat == "weekdays":
            while when.weekday() > 4:
                when += timedelta(days=1)
    if when <= now:
        return "Refused: that time has already passed. Ask the user which day they mean."
    if when > now + timedelta(days=366):
        return "Refused: reminders can be at most a year ahead."
    if not _add({"kind": "reminder", "text": text, "at": when.timestamp(), "repeat": repeat}):
        return "Refused: there are too many reminders already."
    return f"Reminder set for {day_name(when.date())} at {clock(when)}{', ' + REPEATS[repeat] if repeat else ''}: {text}."


def _describe(item: dict, now: float) -> str:
    if item["kind"] == "timer":
        left = item["at"] - now
        return f"{title(item)}, {length(left) + ' left' if left > 0 else 'finished'}"
    when = datetime.fromtimestamp(item["at"])
    return (f"reminder to {item['text']}, {day_name(when.date())} at {clock(when)}"
            f"{', ' + REPEATS[item['repeat']] if item['repeat'] else ''}")


@tool
def list_timers() -> str:
    """List the running timers and coming reminders, with the time left on each timer."""
    items, now = sorted(load(), key=lambda i: i["at"]), time.time()
    return "; ".join(f"number {i['id']}: {_describe(i, now)}" for i in items) + "." if items else "There are no timers or reminders."


@tool
def cancel_timer(which: str) -> str:
    """Cancel a timer or reminder.

    Args:
        which: Its number from list_timers, words from its label or text, "timer" if there is only one timer,
            or "all timers" or "all reminders"
    """
    wanted, now = which.strip().lower(), time.time()
    with _lock:
        items = load()
        words = re.findall(r"[^\W_]+", wanted)
        every = words[:1] in (["all"], ["every"], ["everything"])
        timer, reminder = "timer" in wanted, "reminder" in wanted
        kind = "" if timer == reminder else "timer" if timer else "reminder"
        words = [w for w in words[every:] if w not in ("the", "my", "of", "and", "timer", "timers", "reminder", "reminders", "for", "to", "a")]
        if wanted.isdigit():
            found = [i for i in items if i["id"] == int(wanted)]
        else:
            found = [i for i in items if (not kind or i["kind"] == kind)
                     and all(w.rstrip("s") in _describe(i, now).lower() for w in words)]
            if len(found) > 1 and not every:
                return "Nothing cancelled, because several match. Ask which one: " + "; ".join(
                    f"number {i['id']}: {_describe(i, now)}" for i in found) + "."
        if not found:
            return "Nothing cancelled: no timer or reminder matches that."
        _save([i for i in items if i not in found])
    return "Cancelled: " + "; ".join(_describe(i, now) for i in found) + "."


TOOLS = [set_timer, set_reminder, list_timers, cancel_timer]
