"""What is particular to your home, read from settings.json in the main folder. Every setting is optional.

Copy settings.example.json to settings.json and fill in what you use. Restart the voice server after changing the file by hand.
What the Settings page changes takes effect at once: see change() here, and apply_settings() in the voice server.
"""

import json
import re
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "settings.json"


def _load() -> dict:
    try:
        found = json.loads(FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(found, dict):
            raise ValueError("it should start with { and end with }")
        return found
    except FileNotFoundError:
        return {}
    except ValueError as e:
        print(f"settings.json isn't valid, so it is ignored: {e}", flush=True)
        return {}


def _home(found: dict) -> tuple[float, float, str] | None:
    """Rounded to about a kilometre here, so an exact location never leaves this computer."""
    try:
        lat, lon = float(found["latitude"]), float(found["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return round(lat, 2), round(lon, 2), str(found.get("city") or "").strip() or "your area"


def _exact(found: dict) -> tuple[float, float] | None:
    """The place as it is in the file. Only for working out distances on this computer: never send it anywhere, and never give it to the model."""
    return (float(found["latitude"]), float(found["longitude"])) if _home(found) else None


VOICE_LIMITS = {  # the usual value, the lowest and the highest
    "match": (0.4, 0.2, 0.9),  # at least this alike: it is that person. Higher is stricter
    "mismatch": (0.25, 0.0, 0.9),  # less alike than this: someone else has taken over
    "same_person_seconds": (60, 0, 3600),  # after a clearly recognised voice, an unclear one is the same person's
    "forget_unknown_seconds": (60, 5, 86400),  # after its last reply, an unknown voice's conversation is forgotten
}
LEVELS = ("none", "low", "medium", "high")
MOST_DAYS = 90  # the longest the activity log can be kept
RESEARCH_LIMITS = (5, 1, 30)  # minutes: the usual value, the lowest and the highest


def _voices(found: dict) -> dict:
    """How voice profiles behave. A value that makes no sense is reported, and the usual one is used."""
    usual = VOICE_LIMITS
    given = found.get("voices") or {}
    result = {name: value for name, (value, _, _) in usual.items()}
    if not isinstance(given, dict):
        print('settings.json: "voices" should start with { and end with }, so it is ignored', flush=True)
        return result
    for name, value in given.items():
        if name not in usual:
            print(f'settings.json: there is no voice setting called "{name}"', flush=True)
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not usual[name][1] <= value <= usual[name][2]:
            print(f'settings.json: "{name}" should be a number from {usual[name][1]} to {usual[name][2]}, so {usual[name][0]} is used', flush=True)
        else:
            result[name] = value
    if result["mismatch"] > result["match"]:
        print('settings.json: "mismatch" can\'t be above "match", so they are made equal', flush=True)
        result["mismatch"] = result["match"]
    return result


def _thinking(found: dict) -> dict:
    """How long the model thinks first: "none", "low", "medium" or "high"."""
    result = {"questions": "low", "timed_routines": "high"}
    given = found.get("thinking")
    for name, value in given.items() if isinstance(given, dict) else [] if given is None else [("thinking", given)]:
        if name in result and value in LEVELS:
            result[name] = value
        else:
            print(f'settings.json: "{name}": {value!r} isn\'t known. Inside "thinking", "questions" and "timed_routines" can be '
                  '"none", "low", "medium" or "high". The usual is used', flush=True)
    return result


def _days(found: dict) -> int:
    """How many days the activity log is kept. 0 keeps none."""
    days = found.get("activity_days", 7)
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MOST_DAYS:
        print(f'settings.json: "activity_days" should be a whole number from 0 to {MOST_DAYS}, so 7 is used', flush=True)
        return 7
    return days


def _minutes(found: dict) -> int:
    """How long it may go on looking something up on the web, in the background."""
    usual, low, high = RESEARCH_LIMITS
    minutes = found.get("research_minutes", usual)
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not low <= minutes <= high:
        print(f'settings.json: "research_minutes" should be a whole number from {low} to {high}, so {usual} is used', flush=True)
        return usual
    return minutes


ASSISTANT_USUAL = {"people": [], "off": [], "look_times": ["07:00", "13:00", "19:00"], "thinking": "none", "message_window": ["09:00", "21:30"]}


def is_time(text) -> bool:
    return isinstance(text, str) and bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text))


def assistant_wrong(name: str, value) -> str:
    """What is wrong with one of these settings, or nothing."""
    if name in ("people", "off"):
        return "" if isinstance(value, list) and all(isinstance(p, str) and re.fullmatch(r"[\w-]{1,80}", p) for p in value) else f"{name} should be a list of names"
    if name == "look_times":
        return "" if isinstance(value, list) and 1 <= len(value) <= 6 and all(map(is_time, value)) else "look_times should be one to six times such as 07:00"
    if name == "message_window":
        return "" if isinstance(value, list) and len(value) == 2 and all(map(is_time, value)) and value[0] < value[1] else "message_window should be two times, the earlier one first"
    if name == "thinking":
        return "" if value in LEVELS else "thinking should be none, low, medium or high"
    return f'there is no "{name}"'


def _assistant(found: dict) -> dict:
    """The looks at email and calendar in the background, for everybody in "people". Who connects Google is put there by looks.py, unless they are in "off"."""
    result, given = {k: v for k, v in ASSISTANT_USUAL.items()}, found.get("assistant") or {}
    if not isinstance(given, dict):
        print('settings.json: "assistant" should start with { and end with }, so it is ignored', flush=True)
        return result
    for name, value in given.items():
        if wrong := assistant_wrong(name, value):
            print(f'settings.json: in "assistant", {wrong}, so the usual is used', flush=True)
        else:
            result[name] = sorted(set(value)) if name == "look_times" else value
    return result


def _use(found: dict) -> None:
    """The settings that can change while it runs."""
    global HOME, EXACT, CLOCK_24, VOICES, THINKING, ACTIVITY_DAYS, FULL_DETAILS, SPEAKING_VOICE, RESEARCH_MINUTES, LOG_FOR_RULES, ASSISTANT
    HOME = _home(found)  # (latitude, longitude, city), or None if not filled in
    EXACT = _exact(found)
    CLOCK_24 = str(found.get("clock") or "").strip() == "24"  # 15:05 instead of 3:05 PM
    VOICES = _voices(found)
    THINKING = _thinking(found)
    ACTIVITY_DAYS = _days(found)
    RESEARCH_MINUTES = _minutes(found)
    ASSISTANT = _assistant(found)
    SPEAKING_VOICE = str(found.get("speaking_voice") or "alba").strip().lower()  # one of those in voice/voices.py
    LOG_FOR_RULES = found.get("log_for_rules") is True  # for developers: list what no rule understood, see quick.missed
    FULL_DETAILS = found.get("activity_full_details") is True  # also log what is private, to find out what went wrong


def change(new: dict) -> None:
    """Put these in settings.json, leave everything else in it as it is, and use them from now on.
    Raises ValueError if the file has a mistake in it, because saving would then lose what is in it."""
    try:
        found = json.loads(FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        found = {}
    if not isinstance(found, dict):
        raise ValueError("it should start with { and end with }")
    for name, value in new.items():
        old = found.get(name)
        found[name] = {**old, **value} if isinstance(value, dict) and isinstance(old, dict) else value
    temporary = FILE.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(found, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(FILE)
    finally:
        temporary.unlink(missing_ok=True)
    _use(found)


_found = _load()
_use(_found)
HUE_ONE_ROOM = str(_found.get("hue_one_room") or "").strip()
DEVICE_NETWORK = str(_found.get("device_network") or "").strip()
TUYA_CLIENT_ID = str(_found.get("tuya_client_id") or "").strip()
TUYA_SCHEMA = str(_found.get("tuya_schema") or "").strip()
PAGE_PERSON = str(_found.get("page_person") or "").strip()  # whose Google account the web page uses, if there are several
NO_HOME = "The home location isn't set up. Ask which town they mean, or tell the user to fill in settings.json."
