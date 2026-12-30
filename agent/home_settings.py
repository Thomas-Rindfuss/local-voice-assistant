"""What is particular to your home, read from settings.json in the main folder. Every setting is optional.

Copy settings.example.json to settings.json and fill in what you use. Restart the voice server after a change.
"""

import json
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


def _voices(found: dict) -> dict:
    """How voice profiles behave. A value that makes no sense is reported, and the usual one is used."""
    usual = {
        "match": (0.4, 0.2, 0.9),  # at least this alike: it is that person. Higher is stricter
        "mismatch": (0.25, 0.0, 0.9),  # less alike than this: someone else has taken over
        "same_person_seconds": (60, 0, 3600),  # after a clearly recognised voice, an unclear one is the same person's
        "forget_unknown_seconds": (60, 5, 86400),  # after its last reply, an unknown voice's conversation is forgotten
    }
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
        if name in result and value in ("none", "low", "medium", "high"):
            result[name] = value
        else:
            print(f'settings.json: "{name}": {value!r} isn\'t known. Inside "thinking", "questions" and "timed_routines" can be '
                  '"none", "low", "medium" or "high". The usual is used', flush=True)
    return result


_found = _load()
HOME = _home(_found)  # (latitude, longitude, city), or None if not filled in
HUE_ONE_ROOM = str(_found.get("hue_one_room") or "").strip()
DEVICE_NETWORK = str(_found.get("device_network") or "").strip()
TUYA_CLIENT_ID = str(_found.get("tuya_client_id") or "").strip()
TUYA_SCHEMA = str(_found.get("tuya_schema") or "").strip()
PAGE_PERSON = str(_found.get("page_person") or "").strip()  # whose Google account the web page uses, if there are several
CLOCK_24 = str(_found.get("clock") or "").strip() == "24"  # 15:05 instead of 3:05 PM
VOICES = _voices(_found)
THINKING = _thinking(_found)
NO_HOME = "The home location isn't set up. Ask which town they mean, or tell the user to fill in settings.json."
