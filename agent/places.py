"""Nearby shops and other places with their opening hours, from OpenStreetMap (free, no account).

Sends only what is being looked for and the home location, rounded to about a kilometre. How far away each place is, is worked out
here from the exact location. The one exception is find_address(), for what somebody types into the Settings page to be looked up.
"""

import difflib
import json
import math
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from strands import tool

import home_settings
from weather import find_town

HOME = home_settings.HOME  # never the exact place, because this is what is sent
EXACT = home_settings.EXACT  # only for distances, here
SERVER = "https://overpass-api.de/api/interpreter"
ADDRESSES = "https://nominatim.openstreetmap.org/search"
AGENT = {"User-Agent": "local-voice-assistant/1.0"}
KINDS = {
    "pharmacy": "amenity=pharmacy", "drugstore": "amenity=pharmacy", "gas station": "amenity=fuel", "gas": "amenity=fuel",
    "supermarket": "shop=supermarket", "grocery store": "shop=supermarket", "grocery": "shop=supermarket",
    "coffee shop": "amenity=cafe", "coffee": "amenity=cafe", "cafe": "amenity=cafe", "bank": "amenity=bank",
    "hospital": "amenity=hospital", "library": "amenity=library", "post office": "amenity=post_office",
    "hardware store": "shop=hardware", "gym": "leisure=fitness_centre", "movie theater": "amenity=cinema",
    "liquor store": "shop=alcohol", "bakery": "shop=bakery", "pizza": "cuisine=pizza", "urgent care": "amenity=clinic",
}
DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")


def _get(query: str) -> list[dict]:
    request = Request(SERVER, urlencode({"data": query}).encode(), AGENT)
    with urlopen(request, timeout=9) as response:
        return json.load(response)["elements"]


def find_address(text: str) -> list[dict]:
    """Where an address, town or postal code is, best match first. Sends the text to OpenStreetMap, so use it only for what
    somebody typed to be looked up, and once each time: its free service allows one request a second and no searching while typing."""
    query = {"q": text, "format": "jsonv2", "addressdetails": 1, "limit": 5, "layer": "address", "accept-language": "en"}
    with urlopen(Request(f"{ADDRESSES}?{urlencode(query)}", headers=AGENT), timeout=9) as response:
        hits = json.load(response)
    found = []
    for hit in hits:
        parts = hit.get("address") or {}
        city = next((parts[k] for k in ("city", "town", "village", "municipality", "hamlet", "suburb", "county", "state") if parts.get(k)), hit.get("name") or "")
        city = re.sub(r"^(City|Town|Village) of ", "", city)
        found.append({"label": hit["display_name"][:200], "city": re.sub(r"[^\w .,'()-]", " ", city).strip()[:60] or "Home",
                      "latitude": round(float(hit["lat"]), 5), "longitude": round(float(hit["lon"]), 5)})
    spots = {(round(f["latitude"], 3), round(f["longitude"], 3)): f for f in reversed(found)}  # one for each spot, though a building can have many names
    return [f for f in found if f in spots.values()]


def _time_there(zone: str) -> datetime:
    """The time now in another town, or here if its time zone isn't known."""
    try:
        return datetime.now(ZoneInfo(zone)).replace(tzinfo=None) if zone else datetime.now()
    except (KeyError, ValueError, OSError):
        return datetime.now()


def _hours(text: str, day: int) -> list[tuple[int, int]] | None:
    """Opening and closing minutes for a weekday (Monday is 0), or None if the text is too unusual to be sure."""
    if text.strip() == "24/7":
        return [(0, 1440)]
    found, earlier = [], False
    for rule in filter(None, (r.strip() for r in text.split(";"))):
        if re.match(r"(PH|SH)\b", rule):
            continue
        match = re.fullmatch(r"((?:[A-Z][a-z](?:-[A-Z][a-z])?)(?:\s*,\s*[A-Z][a-z](?:-[A-Z][a-z])?)*)?(?:\s*,\s*PH)?\s*"
                             r"(off|closed|\d\d?:\d\d-\d\d?:\d\d\+?(?:\s*,\s*\d\d?:\d\d-\d\d?:\d\d)*)", rule)
        if not match or (earlier and not match[1]):
            return None
        applies, earlier = not match[1], True
        for part in re.split(r"\s*,\s*", match[1] or ""):
            if part:
                ends = part.split("-")
                if any(e not in DAYS for e in ends):
                    return None
                first, last = DAYS.index(ends[0]), DAYS.index(ends[-1])
                applies |= first <= day <= last if first <= last else day >= first or day <= last
        if applies:
            found = []
            for span in re.findall(r"(\d\d?):(\d\d)-(\d\d?):(\d\d)", match[2]):
                start, end = int(span[0]) * 60 + int(span[1]), int(span[2]) * 60 + int(span[3])
                found.append((start, end if end > start else end + 1440))
    return found


def _clock(minutes: int) -> str:
    if home_settings.CLOCK_24:
        return f"{minutes // 60 % 24:02}:{minutes % 60:02}"
    return "midnight" if minutes % 1440 == 0 else f"{datetime(2000, 1, 1) + timedelta(minutes=minutes % 1440):%I:%M %p}".lstrip("0").replace(":00", "")


def _open(text: str, now: datetime) -> str:
    if not text:
        return "hours not listed"
    if text.strip() == "24/7":
        return "open 24 hours"
    minute, words = now.hour * 60 + now.minute, []
    days = [_hours(text, (now.weekday() + ahead) % 7) for ahead in (-1, 0, 1)]
    if None in days:
        return f"listed hours: {text[:120]}"
    is_open = any(a <= minute < b for a, b in days[1]) or any(minute + 1440 < b for _, b in days[0])
    for name, spans in (("today", days[1]), ("tomorrow", days[2])):
        words.append(f"{name} " + (" and ".join(f"{_clock(a)} to {_clock(b)}" for a, b in spans) or "closed"))
    return f"{'open' if is_open else 'closed'} now, " + ", ".join(words)


def _miles(a, b) -> float:
    x = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 3959 * math.hypot(x, math.radians(b[0] - a[0]))


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("'", ""))


def _fits(where: str, place: str) -> float:
    """How much of what was said is in the place's name, allowing for mishearing."""
    said = [w for w in _words(where) if w not in ("the", "one", "at", "on", "in", "by", "near", "plaza", "store", "road", "street")]
    have = _words(place)
    return sum(bool(difflib.get_close_matches(w, have, 1, 0.75)) for w in said) / len(said) if said else 0


@tool
def find_places(what: str, which: str = "", city: str = "") -> str:
    """Find shops, restaurants and other places near home, with opening and closing times and how far away they are.

    Use this, not web_search, for "when does Safeway close", "is Costco open" or "where's the nearest pharmacy".
    Speech is sometimes misheard: "when did Safeway close" nearly always means "when does Safeway close".

    Args:
        what: The business name, such as "Safeway", or a kind of place, such as "pharmacy" or "gas station"
        which: The branch, shopping center or street the user named, such as "Riverside Plaza". Leave empty otherwise.
        city: Only when the user names another city
    """
    kind = KINDS.get(what.strip().lower().removeprefix("the ").removesuffix("s")) or KINDS.get(what.strip().lower())
    # Apostrophes and hyphens differ from map to map, so anything may stand between the words.
    name = "[^a-z0-9]*".join(re.sub(r"s$", "'?s?", w) if len(w) > 3 else w for w in _words(what))
    if not name:
        return "Say what to look for."
    try:
        elsewhere = city.strip() and city.strip().lower() not in ("home", HOME[2].lower() if HOME else "")
        if not elsewhere and not HOME:
            return home_settings.NO_HOME
        town = find_town(city) if elsewhere else None
        center = town[:2] if town else None if elsewhere else HOME
        start = center if town else EXACT or center  # distances are from here
        if not center:
            return f"I can't find a city called {city}."
        if kind:
            tag, value = kind.split("=")
            search = f'nwr["{tag}"="{value}"](around:8000,{center[0]},{center[1]});'
        else:
            search = f'nwr["name"~"{name}",i](around:25000,{center[0]},{center[1]});'
        found = _get(f"[out:json][timeout:8];{search}out tags center 400;")
    except Exception:
        return "The map service can't be reached right now. Try web_search with the business, the branch and the city."
    places = {}
    for item in found:
        tags = item["tags"]
        if not any(k in tags for k in ("shop", "amenity", "leisure", "tourism", "office", "healthcare", "craft")) or "name" not in tags:
            continue
        if tags.get("amenity") in ("parking", "atm", "charging_station", "parking_entrance"):
            continue
        spot = (item.get("lat") or item["center"]["lat"], item.get("lon") or item["center"]["lon"])
        area = ", ".join(filter(None, (tags.get("branch"), tags.get("addr:street"))))
        sort = (tags.get("amenity") or tags.get("shop") or "").replace("_", " ")
        places.setdefault((tags["name"], area, sort), (
            -_fits(which, f"{tags['name']} {area}"), not kind and _words(tags["name"]) != _words(what), sort == "pharmacy" and not kind,
            _miles(start, spot), f"{tags['name']} ({sort or 'place'}){', ' + area if area else ''}", tags.get("opening_hours", "")))
    if not places:
        return f"The map shows no {what} nearby. Try web_search with the business and the city."
    ranked, now = sorted(places.values()), _time_there(town[3] if town else "")
    note = ""
    if which.strip():
        if ranked[0][0] > -0.5:
            note = f"None is clearly called {which}, so here are the nearest. "
        else:
            ranked = [p for p in ranked if p[0] == ranked[0][0]]
    lines = [f"{label}, {miles:.0f} miles away: {_open(hours, now)}." if miles >= 1 else f"{label}, under a mile away: {_open(hours, now)}."
             for *_, miles, label, hours in ranked[:4]]
    return (f"MAP LISTINGS, for {now:%A %B %d}, {_clock(now.hour * 60 + now.minute)}. {note}Holiday hours aren't included. "
            "Answer with the time asked for; don't tell the user to check it themselves.\n" + "\n".join(lines))
