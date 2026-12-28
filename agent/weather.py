"""Weather from Open-Meteo (free, no account), in Fahrenheit and miles an hour.

Sends only the rounded home location, or the name of a town that was asked about.
"""

import json
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import urlopen

from strands import tool

import home_settings

HOME = home_settings.HOME  # rounded to about a kilometre: the exact place is never sent anywhere
# What the sky does, by WMO weather code (Open-Meteo's "weather_code").
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy"}
WET = {
    51: "drizzle", 53: "drizzle", 55: "drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "snow", 73: "snow", 75: "heavy snow", 77: "snow", 80: "showers", 81: "showers", 82: "heavy showers",
    85: "snow showers", 86: "snow showers", 95: "thunderstorms", 96: "thunderstorms", 99: "thunderstorms",
}
DAY_SKY = {"clear": "sunny", "mostly clear": "mostly sunny"}


def _get_json(url: str, **query) -> dict:
    with urlopen(f"{url}?{urlencode(query)}", timeout=10) as response:
        return json.load(response)


def find_town(place: str) -> tuple[float, float, str, str] | None:
    """Where a town is: latitude, longitude, name and time zone. "Portland, Maine" finds the one in Maine."""
    name, wanted = place.split(",")[0].strip(), place.lower()
    hits = _get_json("https://geocoding-api.open-meteo.com/v1/search", name=name, count=5, language="en").get("results") or []
    hit = next((h for h in hits if any(str(h.get(k, "")).lower() in wanted for k in ("admin1", "country") if h.get(k))), None)
    hit = hit or (hits[0] if hits else None)
    return hit and (hit["latitude"], hit["longitude"], hit["name"], hit.get("timezone") or "")


def _deg(f: float) -> str:
    n = round(f)
    return f"minus {-n}" if n < 0 else str(n)


def _sky_for_day(code: int, cloud: float | None, rain: int) -> str:
    """A day's look. Open-Meteo's daily code is the day's worst hour, so it only counts when rain is likely."""
    if code in WET and rain >= 50:
        return WET[code]
    if cloud is None:
        return DAY_SKY.get(SKY.get(code, "cloudy"), SKY.get(code, "cloudy"))
    return "sunny" if cloud < 20 else "mostly sunny" if cloud < 45 else "partly cloudy" if cloud < 75 else "cloudy"


def _rain_phrase(rain: int, code: int) -> str:
    kind = "storms" if code in (95, 96, 99) else "snow" if code in (71, 73, 75, 77, 85, 86) else "rain"
    if rain < 20:
        return ""
    if rain < 50:
        return f"a {round(rain, -1)} percent chance of {kind}"
    return f"{kind} likely" if rain < 80 else f"{kind} expected"


def _windy(mph: float) -> str:
    return "" if mph < 20 else "breezy" if mph < 30 else "windy"


def _day_sentence(name: str, day: dict, i: int, place: str = "") -> str:
    rain = day["precipitation_probability_max"][i] or 0
    code = day["weather_code"][i]
    look = _sky_for_day(code, day["cloud_cover_mean"][i], rain)
    gusts = day["wind_gusts_10m_max"][i]
    windy = _windy(gusts)
    where = f" in {place}" if place else ""
    text = f"{name}{where} will be {look}{' and ' + windy if windy else ''}, with a high of {_deg(day['temperature_2m_max'][i])}"
    low = day["temperature_2m_min"][i + 1] if i + 1 < len(day["temperature_2m_min"]) else None
    if low is not None:
        text += f" and an overnight low of {_deg(low)}"
    phrase = _rain_phrase(rain, code)
    if look in WET.values():
        pass
    elif phrase:
        text += f", and {phrase}" if not phrase.startswith("a ") else f", with {phrase}"
    else:
        text += ", and it should stay dry"
    if windy:
        text += f". Gusts could reach {round(gusts)} miles an hour"
    return text + "."


def _day_facts(name: str, day: dict, i: int) -> str:
    rain = day["precipitation_probability_max"][i] or 0
    look = _sky_for_day(day["weather_code"][i], day["cloud_cover_mean"][i], rain)
    text = f"{name}: {look}, morning low {_deg(day['temperature_2m_min'][i])} degrees, high {_deg(day['temperature_2m_max'][i])} degrees"
    if i + 1 < len(day["temperature_2m_min"]):
        text += f", overnight low {_deg(day['temperature_2m_min'][i + 1])} degrees"
    return text + f", rain chance {rain} percent, wind gusts up to {round(day['wind_gusts_10m_max'][i])} miles an hour"


def _reply(label: str, sentence: str, facts: list[str]) -> str:
    return (f"SAY THIS for a general weather question: {sentence}\n"
            f"FACTS for {label}, to answer a specific question in your own words: " + "; ".join(facts) + ".")


@tool
def get_weather(when: str = "today", place: str = "") -> str:
    """Get the weather. Use it for any weather question, including what to wear, rain, umbrellas or storms.

    Returns a SAY THIS sentence and a FACTS list. For a general question ("what's the weather", "what's it like
    tomorrow"), say the SAY THIS sentence as it is. For a specific question ("do I need an umbrella", "will it be
    warm enough for shorts"), answer it in a sentence or two from the FACTS, and use no other numbers.

    Args:
        when: "now" for current conditions, "today", "tomorrow", or "week" for the next seven days.
        place: A city or town the user named, e.g. "Tampa" or "Denver, Colorado". Leave empty for home.
    """
    when = when.strip().lower()
    when = "week" if "week" in when or "days" in when else "tomorrow" if "tomorrow" in when else "now" if when in ("now", "current", "currently", "right now") else "today"
    try:
        if place.strip():
            town = find_town(place)
            if not town:
                return f"I couldn't find a place called {place}."
            lat, lon, label, _ = town
        elif HOME:
            lat, lon, label = HOME
        else:
            return home_settings.NO_HOME
        data = _get_json(
            "https://api.open-meteo.com/v1/forecast", latitude=lat, longitude=lon, timezone="auto", forecast_days=7,
            temperature_unit="fahrenheit", wind_speed_unit="mph",
            current="temperature_2m,apparent_temperature,weather_code,wind_gusts_10m,is_day",
            daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,cloud_cover_mean,wind_gusts_10m_max",
        )
    except Exception:
        return "I can't reach the weather service right now."
    now, day = data["current"], data["daily"]

    if when == "tomorrow":
        return _reply(label, _day_sentence("Tomorrow", day, 1, label),
                      [_day_facts("Tomorrow", day, 1)])
    if when == "week":
        names = [datetime.fromisoformat(d).strftime("%A") for d in day["time"]]
        parts = [f"Here's the week in {label}."]
        for i in range(1, len(names)):
            rain = day["precipitation_probability_max"][i] or 0
            look = _sky_for_day(day["weather_code"][i], day["cloud_cover_mean"][i], rain)
            wet = f", {_rain_phrase(rain, day['weather_code'][i])}" if rain >= 40 else ""
            parts.append(f"{names[i]}, {look}, high of {_deg(day['temperature_2m_max'][i])}{wet}.")
        return _reply(label, " ".join(parts), [_day_facts(names[i], day, i) for i in range(1, len(names))])

    look = WET.get(now["weather_code"]) or SKY.get(now["weather_code"], "cloudy")
    if now["is_day"]:
        look = DAY_SKY.get(look, look)
    text = f"Right now in {label} it's {_deg(now['temperature_2m'])} degrees and {look}"
    if abs(now["apparent_temperature"] - now["temperature_2m"]) >= 4:
        text += f", but it feels like {_deg(now['apparent_temperature'])}"
    if now["wind_gusts_10m"] >= 25:
        text += f", with gusts up to {round(now['wind_gusts_10m'])} miles an hour"
    text += "."
    now_facts = (f"Right now: {look}, {_deg(now['temperature_2m'])} degrees, feels like {_deg(now['apparent_temperature'])} degrees, "
                 f"wind gusts {round(now['wind_gusts_10m'])} miles an hour, {'daytime' if now['is_day'] else 'after dark'}")
    if when == "now":
        return _reply(label, text, [now_facts])
    hour = datetime.fromisoformat(now["time"]).hour
    tonight = _deg(day["temperature_2m_min"][1])        # the overnight low comes early tomorrow
    later = f" Today's high is {_deg(day['temperature_2m_max'][0])}, and tonight's low will be {tonight}" if hour < 15 \
        else f" Tonight's low will be {tonight}"
    rain = day["precipitation_probability_max"][0] or 0
    phrase = _rain_phrase(rain, day["weather_code"][0]) if hour < 18 else ""
    if phrase:
        later += f", with {phrase}" if phrase.startswith("a ") else f", and {phrase}"
    return _reply(label, text + later + ".", [now_facts, _day_facts("Today", day, 0), _day_facts("Tomorrow", day, 1)])
