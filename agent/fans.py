"""Ceiling fans made with Tuya parts, over the home network only.

connect_fans.py gets each fan's key once. The keys are saved encrypted for this Windows user in data/fans.bin.
"""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from strands import tool

import iot
import journal
import names
from windows_crypt import protect, unprotect

DATA = Path(__file__).resolve().parent / "data"
KEYS, PLACES = DATA / "fans.bin", DATA / "fans.json"  # keys (encrypted), last known addresses
PORT, VERSIONS = 6668, (3.3, 3.4, 3.5)
CODES = {  # what each control may be called, by model
    "on": ("switch", "fan_switch", "switch_fan", "fan_power"),
    "speed": ("fan_speed", "fan_speed_percent", "fan_speed_enum", "windspeed", "speed"),
    "direction": ("fan_direction", "direction"),
    "light": ("light", "switch_led", "switch_light", "light_switch", "led_switch"),
    "light_brightness": ("bright_value", "bright_value_v2", "bright_value_1", "brightness"),
}
_lock = threading.Lock()  # a fan takes one connection at a time


class FanError(Exception):
    pass


def load() -> list[dict]:
    try:
        return json.loads(unprotect(KEYS.read_bytes()))
    except (OSError, ValueError):
        return []


def save(fans: list[dict]) -> None:
    DATA.mkdir(exist_ok=True)
    KEYS.write_bytes(protect(json.dumps(fans).encode()))


def _places() -> dict:
    try:
        return json.loads(PLACES.read_text())
    except (OSError, ValueError):
        return {}


def _open(fan: dict, address: str, version: float):
    """A connection and the fan's values now, or None if it isn't this fan (its key only fits itself)."""
    import tinytuya

    device = tinytuya.Device(fan["id"], address, fan["key"], version=version, connection_timeout=3)
    device.set_socketRetryLimit(1)
    device.set_socketPersistent(True)
    try:
        reply = device.status()
    except Exception:
        reply = None
    if isinstance(reply, dict) and reply.get("dps"):
        return device, reply["dps"]
    device.close()
    return None


def connect(fan: dict):
    place = _places().get(fan["id"])
    if place and (link := _open(fan, *place)):
        return link
    others = {tuple(p)[0] for i, p in _places().items() if i != fan["id"]}

    def tries(address):
        for version in VERSIONS:
            if link := _open(fan, address, version):
                return address, version, link
        return None

    with ThreadPoolExecutor(8) as pool:
        for hit in pool.map(tries, sorted(iot.answering(PORT), key=lambda a: a in others)):
            if hit:
                DATA.mkdir(exist_ok=True)
                PLACES.write_text(json.dumps({**_places(), fan["id"]: hit[:2]}))
                return hit[2]
    raise FanError(f"The {fan['name']} can't be reached. It may be switched off at the wall.")


def control(fan: dict, what: str) -> tuple[str, dict]:
    for code in CODES[what]:
        for number, dial in fan["controls"].items():
            if dial["code"] == code:
                return number, dial
    return "", {}


def _choose(which: str) -> dict:
    fans = load()
    if not fans:
        raise FanError("No ceiling fans are connected yet.")
    plain = lambda name: re.sub(r"\b(the|ceiling|fans?)\b", " ", name.lower()).strip()
    if not plain(which):
        if len(fans) == 1:
            return fans[0]
        raise FanError("Nothing changed. Ask which fan: " + ", ".join(f["name"] for f in fans) + ".")
    found = names.match(plain(which), {f["id"]: plain(f["name"]) or f["name"] for f in fans})
    if len(found) != 1:
        raise FanError(f"Nothing changed: {'several fans match' if found else f'there is no connected fan called {which}'}. "
                       "Connected fans: " + ", ".join(f["name"] for f in fans) + "." + ("" if found else names.close(which, [f["name"] for f in fans])))
    return next(f for f in fans if f["id"] == found[0])


def _speed(dial: dict, wanted: str):
    """The fan's own value for 'low', 'medium', 'high', '4' or '50%'."""
    text = wanted.strip().lower()
    share = {"low": 0.2, "lowest": 0.01, "min": 0.01, "medium": 0.5, "high": 0.8, "max": 1, "maximum": 1, "full": 1,
             "highest": 1}.get(text)
    number = re.fullmatch(r"(\d+)\s*(%|percent)?", text)
    if share is None and not number:
        raise FanError(f"Nothing changed: {wanted} isn't a speed.")
    values = dial["values"]
    steps = values["range"] if dial["type"] == "Enum" else None
    top = len(steps) if steps else int(values["max"])
    low = 1 if steps else int(values["min"])
    if share is None:
        share = int(number[1]) / 100 if number[2] else None
    if share is None:
        level = int(number[1])
        if level > top:
            raise FanError(f"Nothing changed: the fastest speed is {top}.")
    else:
        level = top if text == "high" and top <= 4 else round(top * share)
    level = max(low, 1, min(top, level))
    return (steps[level - 1] if steps else level), level, top


def describe(fan: dict, now: dict) -> str:
    def value(what):
        number, dial = control(fan, what)
        return now.get(number), dial

    on, _ = value("on")
    text = f"{fan['name']}: " + ("on" if on else "off" if on is not None else "state unknown")
    speed, dial = value("speed")
    if on and speed is not None:
        steps = dial["values"].get("range")
        text += f" at speed {steps.index(speed) + 1 if steps and speed in steps else speed} of {len(steps) if steps else dial['values'].get('max')}"
    direction, _ = value("direction")
    if on and direction:
        text += f", {direction}"
    light, _ = value("light")
    if light is not None:
        text += f", its light is {'on' if light else 'off'}"
    return text + "."


@tool
def list_fans() -> str:
    """List the ceiling fans: which are on, their speed and direction, and whether their lights are on."""
    fans = load()
    if not fans:
        return "No ceiling fans are connected yet."
    lines = []
    with _lock:
        for fan in fans:
            try:
                device, now = connect(fan)
                device.close()
                lines.append(describe(fan, now))
            except FanError as e:
                lines.append(str(e))
    return "\n".join(lines)


@tool
def set_fan(which: str = "", on: bool | None = None, speed: str = "", direction: str = "", light: bool | None = None,
            light_brightness: int | None = None) -> str:
    """Control a ceiling fan or the light that is part of it. Set only what the user asked for.

    Args:
        which: The room or fan name, such as "bedroom". Leave empty if the user didn't say.
        on: True to start the fan, False to stop it. Not for its light.
        speed: "low", "medium", "high", "max", a speed number such as "4", or a percentage such as "50%"
        direction: "forward" (cooling, summer) or "reverse" (winter)
        light: True or False to turn the fan's own light on or off
        light_brightness: Percent from 1 to 100 for the fan's own light
    """
    try:
        fan, wanted, said = _choose(which), {}, []

        def want(what, value, words):
            number, dial = control(fan, what)
            if not number:
                raise FanError(f"Nothing changed: the {fan['name']} has no control for {what.replace('_', ' ')}.")
            wanted[number] = value(dial) if callable(value) else value
            said.append(words)

        if on is False:
            want("on", False, "off")
        elif on or speed.strip() or direction.strip():
            want("on", True, "on")
        if speed.strip() and on is not False:
            _, dial = control(fan, "speed")
            if not dial:
                raise FanError(f"Nothing changed: the {fan['name']} has no speed control.")
            value, level, top = _speed(dial, speed)
            want("speed", value, f"speed {level} of {top}")
        if direction.strip() and on is not False:
            way = direction.strip().lower()
            if way not in ("forward", "reverse"):
                raise FanError("Nothing changed: the direction is forward or reverse.")
            want("direction", way, way)
        if light is False:
            want("light", False, "light off")
        elif light or light_brightness:
            want("light", True, "light on")
            if light_brightness:
                share = max(1, min(100, light_brightness))
                want("light_brightness", lambda c: max(int(c["values"]["min"]), round(int(c["values"]["max"]) * share / 100)),
                     f"light at {share} percent")
        if not wanted:
            return "Nothing changed: say on, off, a speed, a direction or something for its light."

        with _lock:
            device, now = connect(fan)
            speed, dial = control(fan, "speed")
            steps = (dial.get("values") or {}).get("range")
            level = steps.index(now[speed]) + 1 if steps and now.get(speed) in steps else now.get(speed)
            on, lamp = control(fan, "on")[0], control(fan, "light")[0]
            if set(wanted) - {lamp}:
                journal.was(fan["id"], {"on": now.get(on), "speed": level})
            if lamp in wanted:
                journal.was(fan["id"] + " light", {"on": now.get(lamp)})
            try:
                device.set_multiple_values(wanted)
                for _ in range(4):  # only say it's done once the fan itself says so
                    time.sleep(0.4)
                    now = (device.status() or {}).get("dps") or {}
                    if all(now.get(n) == v for n, v in wanted.items()):
                        return f"Done: {fan['name']} set to {', '.join(said)}."
            finally:
                device.close()
        return f"The {fan['name']} was told, but didn't confirm the change. Ask the user to check it."
    except FanError as e:
        return str(e)


TOOLS = [list_fans, set_fan]
