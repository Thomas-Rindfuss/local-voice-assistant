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


_found = _load()
HOME = _home(_found)  # (latitude, longitude, city), or None if not filled in
HUE_ONE_ROOM = str(_found.get("hue_one_room") or "").strip()
DEVICE_NETWORK = str(_found.get("device_network") or "").strip()
TUYA_CLIENT_ID = str(_found.get("tuya_client_id") or "").strip()
TUYA_SCHEMA = str(_found.get("tuya_schema") or "").strip()
CLOCK_24 = str(_found.get("clock") or "").strip() == "24"  # 15:05 instead of 3:05 PM
NO_HOME = "The home location isn't set up. Ask which town they mean, or tell the user to fill in settings.json."
