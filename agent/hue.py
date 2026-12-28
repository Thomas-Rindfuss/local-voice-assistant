"""Philips Hue lights, through the bridge on the home network. Nothing goes to the internet.

    python hue.py pair 192.168.1.20     then press the round button on the bridge

The bridge's key is saved encrypted for this Windows user in data/hue.bin, with the bridge's certificate, so
the key is only ever sent to that same bridge.
"""

import hashlib
import http.client
import json
import re
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import home_settings
import journal
import names
from windows_crypt import protect, unprotect

FILE = Path(__file__).resolve().parent / "data" / "hue.bin"
ONE_ROOM = home_settings.HUE_ONE_ROOM  # if all the Hue lights are in one room, its name: they then act as one.
# The bridge's room of that name decides which lights those are. Empty = use all the bridge's rooms.
COLORS = {  # hue, saturation
    "red": (0, 254), "orange": (5000, 254), "yellow": (10500, 254), "green": (25500, 254), "teal": (33000, 254),
    "cyan": (35000, 254), "blue": (46000, 254), "purple": (49500, 254), "violet": (49500, 254),
    "magenta": (54500, 254), "pink": (58000, 170),
}
WHITES = {"candlelight": 500, "warm white": 400, "warm": 400, "soft white": 366, "white": 300, "neutral white": 250,
          "cool white": 200, "cool": 200, "daylight": 156}  # colour temperature in mireds
NOT_CONNECTED = "The Hue lights aren't connected."


class HueError(Exception):
    pass


class NoConnection(OSError):
    """Nothing was sent, so it is safe to try the bridge's other address."""


# ---- the bridge ----

def _request(host: str, method: str, path: str, body=None, pinned: str = "") -> tuple[dict | list, str]:
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # it makes its own; compared below instead
    connection = http.client.HTTPSConnection(host, 443, timeout=6, context=context)
    try:
        try:
            connection.connect()
        except OSError as e:
            raise NoConnection(str(e)) from e
        seen = hashlib.sha256(connection.sock.getpeercert(binary_form=True)).hexdigest()
        if pinned and seen != pinned:
            raise HueError("The device at the bridge's address isn't the Hue bridge that was paired.")
        connection.request(method, path, json.dumps(body) if body is not None else None)
        return json.loads(connection.getresponse().read()), seen
    finally:
        connection.close()


def load() -> dict:
    try:
        return json.loads(unprotect(FILE.read_bytes()))
    except (OSError, ValueError):
        raise HueError(NOT_CONNECTED) from None


def paired() -> bool:
    return FILE.exists()


def _call(method: str, path: str, body=None):
    saved, problem = load(), None
    for host in saved["hosts"]:  # by address, then by name in case the router gave it a new address
        try:
            result, _ = _request(host, method, f"/api/{saved['key']}/{path}", body, saved["certificate"])
            break
        except NoConnection as e:
            problem = e
        except (OSError, http.client.HTTPException, ValueError) as e:  # it may have been done, so never send it twice
            raise HueError("The Hue bridge didn't answer, so the lights may or may not have changed.") from e
    else:
        raise HueError("I can't reach the Hue bridge right now.") from problem
    if isinstance(result, list) and result and all("error" in r for r in result):
        kind = result[0]["error"].get("type")
        raise HueError("The Hue bridge no longer accepts this PC, so it has to be paired again." if kind == 1
                       else "The light didn't accept that: " + result[0]["error"].get("description", "unknown problem"))
    return result


def pair(host: str, seconds: int = 900) -> bool:
    config, certificate = _request(host, "GET", "/api/0/config")
    name = config["mac"].replace(":", "") + ".lan"
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            answer = _request(host, "POST", "/api", {"devicetype": "muse_glimmer#pc"}, certificate)[0][0]
        except OSError:
            answer = {}
        if "success" in answer:
            FILE.parent.mkdir(exist_ok=True)
            FILE.write_bytes(protect(json.dumps(
                {"hosts": [host, name], "key": answer["success"]["username"], "certificate": certificate}).encode()))
            return True
        time.sleep(2)
    return False


# ---- finding what was meant ----

def _rooms() -> dict[str, dict]:
    return {i: g for i, g in _call("GET", "groups").items() if g["type"] in ("Room", "Zone")}


def _one_room(lights: dict) -> tuple[str, list[str]]:
    """The bridge's group number for ONE_ROOM and its lights."""
    rooms = _rooms()
    for i, room in rooms.items():
        if room["name"].lower() == ONE_ROOM.lower():
            return i, [n for n in room["lights"] if n in lights]
    raise HueError(f"Nothing changed: hue_one_room in settings.json is {ONE_ROOM}, but the bridge has no such room. It has: "
                   f"{', '.join(r['name'] for r in rooms.values()) or 'none'}.")


def is_one_room(where: str) -> bool:
    """Whether this means all the Hue lights together, such as "kitchen", "the down lights" or "hue"."""
    if not ONE_ROOM:
        return False
    room, rest = ONE_ROOM.lower(), {"down", "downlight", "downlights", "recessed", "ceiling", "hue", "philips"}
    words = set(names.plain(where).split())
    return bool(words) and words <= rest | {room} or bool(names.match(where, {"": room}))


def _is_plug(light: dict) -> bool:
    return "plug" in light.get("type", "").lower() or light.get("config", {}).get("archetype") == "plug"


# ---- used by lights.py and quick.py ----

def places() -> list[tuple[str, str]]:
    """What can be named, as (name, "room", "zone", "light" or "plug"). Lights that are in a room are left out."""
    if ONE_ROOM:
        return [(ONE_ROOM, "room")]
    lights, groups = _call("GET", "lights"), _rooms().values()
    placed = {i for g in groups if g["type"] == "Room" for i in g["lights"]}
    return [(g["name"], g["type"].lower()) for g in groups] + [
        (light["name"], "plug" if _is_plug(light) else "light") for i, light in lights.items() if i not in placed]


def knows(where: str) -> str:
    """How well a name fits something on the bridge: "same", "part" or "" for not at all."""
    if ONE_ROOM:
        return ("same" if names.same(where, {"": ONE_ROOM}) else "part") if is_one_room(where) else ""
    known = [r["name"] for r in _rooms().values()] + [light["name"] for light in _call("GET", "lights").values()]
    known = dict(enumerate(known))
    return "same" if names.same(where, known) else "part" if names.match(where, known) else ""


def _friendly(work) -> str:
    try:
        return work()
    except HueError as e:
        return str(e)


def list_lights() -> str:
    """The rooms and lights, which are on, and each room's scenes."""
    def work():
        lights, scenes = _call("GET", "lights"), _call("GET", "scenes")
        if ONE_ROOM and lights:
            group, ids = _one_room(lights)
            states = [lights[i]["state"] for i in ids]
            there = [s for s in states if s.get("reachable", True)]
            lit = [s for s in there if s["on"]]
            levels = sorted({round(s["bri"] / 2.54) for s in lit if "bri" in s})
            look = ("not reachable" if not there else "off" if not lit else
                    ("on" if len(lit) == len(there) else f"{len(lit)} of {len(there)} on")
                    + (f" at {levels[0]} percent" if len(levels) == 1 else f" at {levels[0]} to {levels[-1]} percent" if levels else ""))
            away = len(states) - len(there)
            named = sorted({s["name"] for s in scenes.values() if group in ("0", s.get("group"))})
            return (f"{ONE_ROOM}: {look}." + (f" {away} of its lights can't be reached." if there and away else "")
                    + (f" Scenes: {', '.join(named)}." if named else ""))
        rooms, lines = _rooms(), []
        for i, room in rooms.items():
            inside = []
            for light in (lights[n] for n in room["lights"] if n in lights):
                state = light["state"]
                look = "not reachable" if not state.get("reachable", True) else "off" if not state["on"] else \
                    f"on at {round(state['bri'] / 2.54)} percent" if "bri" in state else "on"
                inside.append(f"{light['name']}{' (a plug)' if _is_plug(light) else ''} {look}")
            named = sorted({s["name"] for s in scenes.values() if s.get("group") == i})
            lines.append(f"{room['name']}: {', '.join(inside) or 'no lights'}."
                         + (f" Scenes: {', '.join(named)}." if named else ""))
        placed = {n for room in rooms.values() for n in room["lights"]}
        if loose := [light["name"] for n, light in lights.items() if n not in placed]:
            lines.append(f"Not in a room: {', '.join(loose)}.")
        return "\n".join(lines) or "There are no lights on the bridge."

    return _friendly(work)


def set_lights(where: str, on: bool | None = None, brightness: int | None = None, brightness_change: int | None = None,
               color: str = "", scene: str = "") -> str:
    """The arguments are explained in lights.py."""
    def work():
        body, said = {}, []
        if brightness is not None and brightness <= 0 or on is False:
            body, said = {"on": False}, ["off"]
        else:
            if on:
                body["on"] = True
                said.append("on")
            if brightness is not None:
                body.update(on=True, bri=max(1, round(min(brightness, 100) * 2.54)))
                said.append(f"{min(brightness, 100)} percent")
            elif brightness_change:
                body["bri_inc"] = max(-254, min(254, round(brightness_change * 2.54)))
                said.append("brighter" if brightness_change > 0 else "dimmer")
            if tint := color.strip().lower():
                if tint in COLORS:
                    body.update(on=True, hue=COLORS[tint][0], sat=COLORS[tint][1])
                elif tint in WHITES:
                    body.update(on=True, ct=WHITES[tint])
                else:
                    return f"Nothing changed: {color} isn't a colour I know. Use one of {', '.join([*COLORS, *WHITES])}."
                said.append(tint)
        if not body and not scene.strip():
            return "Nothing changed: say on, off, a brightness, a colour or a scene."

        lights, rooms = _call("GET", "lights"), {} if ONE_ROOM else _rooms()
        together = is_one_room(where)
        everything = names.plain(where) in names.ALL
        if ONE_ROOM and (everything or together):
            name, (group, ids) = ONE_ROOM, _one_room(lights)
        elif everything:
            name, group, ids = "All the lights", "0", list(lights)
        elif ONE_ROOM:
            return f"Nothing changed: there is no room or light called {where}. There is: {ONE_ROOM}." + names.close(where, [ONE_ROOM])
        elif found := names.match(where, {i: r["name"] for i, r in rooms.items()}):
            if len(found) > 1:
                return "Nothing changed, several rooms match. Ask which: " + ", ".join(rooms[i]["name"] for i in found) + "."
            group, name = found[0], rooms[found[0]]["name"]
            ids = [i for i in rooms[group]["lights"] if i in lights]
        elif found := names.match(where, {i: light["name"] for i, light in lights.items()}):
            if len(found) > 1:
                return "Nothing changed, several lights match. Ask which: " + ", ".join(lights[i]["name"] for i in found) + "."
            group, name, ids = "", lights[found[0]]["name"], found
        else:
            return (f"Nothing changed: there is no room or light called {where}. Rooms: "
                    f"{', '.join(r['name'] for r in rooms.values())}. Lights: {', '.join(l['name'] for l in lights.values())}."
                    + names.close(where, [r["name"] for r in rooms.values()] + [l["name"] for l in lights.values()]))

        if scene.strip():
            if not group or everything:
                return "Nothing changed: a scene needs a room."
            scenes = {i: s["name"] for i, s in _call("GET", "scenes").items() if group in ("0", s.get("group"))}
            chosen = names.match(scene, scenes)
            if not chosen:
                return f"Nothing changed: {name} has no scene called {scene}. It has: {', '.join(sorted(set(scenes.values()))) or 'none'}." + names.close(scene, scenes.values())
            journal.was(f"hue {name}", {i: dict(lights[i]["state"]) for i in ids if lights[i]["state"].get("reachable", True)})
            _call("PUT", f"groups/{group}/action", {"scene": chosen[0]})
            return f"Done: {name} is set to the {scenes[chosen[0]]} scene."

        if group:  # something plugged into a smart plug may not be a lamp, so only do that when it's named
            skipped = [i for i in ids if _is_plug(lights[i])]
            ids = [i for i in ids if i not in skipped]
        else:
            skipped = []
        if not ids:
            return f"Nothing changed: {name} has no lights, only plugs. Name the plug to switch it."
        tint, kinds = color.strip().lower(), {lights[i].get("type", "").lower() for i in ids}
        if tint in COLORS and not kinds & {"extended color light", "color light"}:
            return f"Nothing changed: {name} can't show colours" + (
                ", only shades of white from candlelight to daylight." if "color temperature light" in kinds else ".")
        if tint in WHITES and not kinds & {"extended color light", "color temperature light"}:
            return f"Nothing changed: {name} can only be dimmed."
        away_ids = [i for i in ids if not lights[i]["state"].get("reachable", True)]
        away = [lights[i]["name"] for i in away_ids]
        if len(away) == len(ids):
            return f"Nothing changed: {name} can't be reached. It may be switched off at the wall."
        journal.was(f"hue {name}", {i: dict(lights[i]["state"]) for i in ids if i not in away_ids})
        if group and not skipped:
            _call("PUT", f"groups/{group}/action", body)
        else:
            def one(i):
                try:
                    _call("PUT", f"lights/{i}/state", body)
                    return ""
                except HueError as e:
                    return f"{lights[i]['name']}: {e}"

            with ThreadPoolExecutor(4) as pool:
                problems = [p for p in pool.map(one, ids) if p]
            if len(problems) == len(ids):
                return "Nothing changed. " + " ".join(problems)
        result = f"Done: {name} {'are' if everything and not ONE_ROOM else 'set to'} {', '.join(said)}."
        return result + (f" These couldn't be reached: {', '.join(away)}." if away else "")

    return _friendly(work)


def restore(states: dict) -> str:
    """Put each light back as the journal has it: on or off, brightness and shade."""
    def work():
        def one(i):
            old = states[i]
            body = {"on": bool(old["on"])}
            if old["on"]:
                keys = {"ct": ["ct"], "hs": ["hue", "sat"], "xy": ["xy"]}.get(old.get("colormode"), [])
                body.update({k: old[k] for k in ["bri", *keys] if k in old})
            _call("PUT", f"lights/{i}/state", body)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, states))
        return "Done: put back as before."

    return _friendly(work)


if __name__ == "__main__":
    if sys.argv[1:2] != ["pair"] or len(sys.argv) != 3:
        sys.exit("Usage: python hue.py pair <bridge address>")
    print("Press the round button on top of the Hue bridge.", flush=True)
    if not pair(sys.argv[2]):
        sys.exit("The button wasn't pressed in time, so nothing was connected.")
    print("Connected.\n" + list_lights())
