"""One pair of light tools for everything: Philips Hue and Kasa."""

from concurrent.futures import ThreadPoolExecutor

from strands import tool

import hue
import kasa
import names


@tool
def list_lights() -> str:
    """List the lights and plugs, which are on, and each Hue room's scenes. Use it to answer questions about the lights,
    or when a room or light name isn't found."""
    lines = []
    if hue.paired():
        lines.append(hue.list_lights())
    for d in sorted(kasa.devices(), key=lambda d: d["name"]):
        look = "off" if not d["on"] else "on" if kasa.is_plug(d) else f"on at {d['brightness']} percent"
        lines.append(f"{d['name']}{' (a plug)' if kasa.is_plug(d) else ''}: {look}.")
    return "\n".join(lines) or "No lights can be reached right now."


@tool
def set_lights(where: str, on: bool | None = None, brightness: int | None = None, brightness_change: int | None = None,
               color: str = "", scene: str = "") -> str:
    """Control the lights and plugs. Set only what the user asked for. A dimmed or coloured light comes on by itself.
    A light that is part of a ceiling fan is in set_fan instead.

    Args:
        where: A room, zone or light name such as "kitchen" or "desk lamp", or "all" for every light
        on: True to turn on, False to turn off
        brightness: Percent from 1 to 100
        brightness_change: Percent to add or take away, for "brighter" (25), "dimmer" (-25)
        color: red, orange, yellow, green, teal, cyan, blue, purple, magenta, pink, candlelight, warm white, white,
            cool white or daylight
        scene: The name of one of the room's scenes, such as "relax". Use nothing else with it except where.
    """
    everything = names.plain(where) in names.ALL
    found, on_hue = [], hue.paired()
    if on_hue and not everything:
        try:
            on_hue = hue.knows(where)
        except hue.HueError as e:
            on_hue = str(e)  # said below, unless a Kasa light has that name
    if not scene.strip():
        for search in (False, True):  # look for new devices only if the name isn't known
            known = kasa.devices(search)
            if everything:
                found = [d for d in known if not kasa.is_plug(d)]  # who knows what is plugged in, so only by name
            else:
                found = [d for d in known if d["id"] in names.match(where, {d["id"]: d["name"] for d in known})]
            if found or on_hue:
                break
        if found and not everything:  # an exact name on one side beats part of a name on the other
            exact = names.same(where, {d["id"]: d["name"] for d in found})
            if exact:
                on_hue = on_hue if on_hue == "same" else ""
            elif on_hue == "same":
                found = []
    from_hue = hue.set_lights(where, on, brightness, brightness_change, color, scene) if hue.paired() and (on_hue or not found) else ""
    if not found:
        if from_hue:
            if "there is no room or light called" in from_hue and (others := [d["name"] for d in kasa.devices()]):
                from_hue += f" Also: {', '.join(others)}." + ("" if "Did you mean" in from_hue else names.close(where, others))
            return from_hue
        if hue.is_one_room(where):
            return f"Nothing changed: the {hue.ONE_ROOM} lights are on the Hue bridge, which hasn't been connected yet."
        if scene.strip():
            return "Nothing changed: scenes need the Hue lights, which aren't connected yet."
        others = [d["name"] for d in kasa.devices()]
        return (f"Nothing changed: there is no light called {where}. There are: {', '.join(others) or 'none reachable'}."
                + names.close(where, others))
    if len(found) > 1 and not everything:
        return "Nothing changed, several match. Ask which: " + ", ".join(d["name"] for d in found) + "."
    if on is None and brightness is None and not brightness_change:
        mine = f"Nothing changed: {found[0]['name']} can't change colour." if color.strip() and not everything else ""
        return " ".join(filter(None, (from_hue, mine))) or "Nothing changed: say on, off or a brightness."

    def one(device):
        try:
            return True, kasa.change(device, on, brightness, brightness_change)
        except kasa.NotDimmable as e:
            return False, str(e)
        except OSError:
            return False, f"{device['name']} didn't answer"

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, found))
    good, bad = [t for ok, t in results if ok], [t for ok, t in results if not ok]
    mine = (f"Done: {', '.join(good)}." if good else "Nothing changed.") + (f" But {', '.join(bad)}." if bad else "")
    if color.strip():
        mine += " Those can't change colour."
    return mine if not from_hue or "there is no room or light called" in from_hue else f"{from_hue} {mine}"


TOOLS = [list_lights, set_lights]
