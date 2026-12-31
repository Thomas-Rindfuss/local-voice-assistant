"""The pages for routines, the activity log, settings and status, next to the voice page.

There is no sign-in, because only this PC can open them. What keeps other websites in the same browser out:

    the server answers only to localhost, so another name can't point to it (TrustedHostMiddleware in server.py)
    a change needs an Origin of our own page and a JSON body, which another website can't send
    nothing may show these pages inside its own, to trick someone into clicking

Keys, passwords and sign-ins are never sent to the page: only whether they are set up.
"""

import asyncio
import json
import logging
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

import fans
import google_tools
import home_settings
import hue
import places
import timers
import voices
import web_search
from history import key_of
from routines import MAX_ROUTINES, MAX_STEPS, PRIVATE, describe, phrases_of, problem, when

WEB = Path(__file__).resolve().parent / "web"
FILES = {"": "index.html", "style.css": "style.css", "talk.js": "talk.js", "tasks.js": "tasks.js", "app.js": "app.js", "helper.js": "helper.js", "mic.js": "mic.js", "icon.svg": "icon.svg"}
MOST_BYTES = 100_000
MODEL_HEALTH = os.environ.get("MUSE_BASE_URL", "http://127.0.0.1:8080/v1").removesuffix("/v1") + "/health"

log = logging.getLogger("voice.admin")
router = APIRouter()


# ---- who may use it ----

def only_our_page(origins):
    async def check(request: Request, call_next):
        refused = None
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none") and request.url.path.startswith("/api"):
            refused = JSONResponse({"error": "Only the assistant's own page can use this."}, 403)
        elif request.method not in ("GET", "HEAD"):
            if request.headers.get("origin") not in origins():
                refused = JSONResponse({"error": "Only the assistant's own page can change something."}, 403)
            elif request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                refused = JSONResponse({"error": "This should be JSON."}, 415)
        response = refused or await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; "
                                       f"connect-src 'self' ws://{request.headers.get('host', '')}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        })
        return response

    return check


def away_places(state) -> list[str]:
    """The places away from home that somebody has linked, for lists on the page."""
    return [name for name in timers.AWAY if (found := getattr(state, name.lower(), None)) and found.state["links"]]


async def body_of(request: Request) -> dict:
    content = b""
    async for part in request.stream():
        content += part
        if len(content) > MOST_BYTES:
            raise HTTPException(413, "That is too long.")
    try:
        found = json.loads(content or b"{}")
    except ValueError:
        found = None
    if not isinstance(found, dict):
        raise HTTPException(400, "That isn't valid JSON.")
    return found


def refuse(why: str, code=422):
    return JSONResponse({"error": why[:1].upper() + why[1:]}, code)


# ---- routines ----

# The page shows and changes everybody's routines: it can't know who is looking, and routines aren't secret in one household.
# By voice, only the person a routine belongs to can start or change it.

def reads_google(routine: dict) -> bool:
    return any(PRIVATE.search(step.get("ask", "")) for step in routine["steps"])


def shown(book, file, routine: dict) -> dict:
    ran = book.state.get("ran", {}).get(routine["name"], (0, ""))
    return {"id": file.stem, "version": str(book.files[file][0]), "name": routine["name"], "on": routine.get("on") is not False,
            "person": routine.get("person") or "", "ran_at": ran[0] or None, "google": reads_google(routine) and google_tools.has_account(routine.get("person")),
            "routine": routine, "when": when(routine), "phrases": phrases_of(routine), "text": describe(routine), "trouble": ran[1]}


def find(book, name: str):
    found = next(((f, r) for f, r in book.all() if f.stem == name), None)
    if not found:
        raise HTTPException(404, "That routine isn't there any more. It may have been deleted or renamed.")
    return found


def book_of(request: Request):
    if not (book := request.app.state.engines.routines):
        raise HTTPException(503, "Routines are switched off.")
    return book


def whose(new: dict) -> str:
    """What is wrong with the person it belongs to, or nothing. Fills in the person if there is only one it can be."""
    connected = google_tools.people()
    if not connected or not reads_google(new):
        return ""
    if not new.get("person"):
        if len(connected) > 1:
            return "it reads email, the calendar or packages, so choose whose Google account it uses."
        new["person"] = connected[0]
    if not google_tools.has_account(new["person"]):
        return f"{new['person']} hasn't connected a Google account. Choose someone who has, so that it can read email or the calendar."
    return ""


def check(book, new: dict, file=None) -> str:
    """What is wrong with it, or nothing: the same checks as by voice."""
    if wrong := problem(new):
        return wrong + "."
    if len(new["name"]) > 60 or len(new.get("description") or "") > 200:
        return "the name can have 60 characters, and the description 200."
    return book.wrong(new, file) or whose(new)


@router.get("/api/routines")
async def routines(request: Request):
    book, engines = book_of(request), request.app.state.engines
    known = list(engines.who.known) if engines.who else []
    people = sorted({key_of(p): p for p in [*google_tools.people(), *known]}.values())
    return {
        "routines": [shown(book, f, r) for f, r in book.all()],
        "broken": [{"file": name, "why": why} for name, why in book.broken.items()],
        "echos": [link.name for link in request.app.state.links] + away_places(request.app.state), "people": [{"name": p, "google": google_tools.has_account(p)} for p in people],
        "devices": sorted({d.where for d in engines.quick.names.devices}), "most_steps": MAX_STEPS, "most": MAX_ROUTINES,
    }


@router.post("/api/routines")
async def add_routine(request: Request):
    book, new = book_of(request), (await body_of(request)).get("routine")
    if wrong := check(book, new):
        return refuse(wrong)
    book.save(new)
    return {"ok": True}


@router.put("/api/routines/{name}")
async def change_routine(name: str, request: Request):
    book, given = book_of(request), await body_of(request)
    file, old = find(book, name)
    if given.get("version") != str(book.files[file][0]):
        return refuse("this routine was changed somewhere else in the meantime. Close it and open it again.", 409)
    if wrong := check(book, new := given.get("routine"), file):
        return refuse(wrong)
    book.save(new, file)
    book.renamed(old["name"], new["name"])
    return {"ok": True}


@router.delete("/api/routines/{name}")
async def delete_routine(name: str, request: Request):
    file, _ = find(book_of(request), name)
    file.unlink(missing_ok=True)
    return {"ok": True}


@router.post("/api/routines/{name}/run")
async def run_routine(name: str, request: Request):
    """Try it now. It really switches the devices. What it would say is shown on the page."""
    book, engines, running = book_of(request), request.app.state.engines, request.app.state.trying
    _, routine = find(book, name)
    if name in running:
        return refuse("it is already running.", 409)
    running.add(name)
    try:
        said, trouble, calls = await engines.run_due(routine, by="tried")
        book.ran(routine, trouble.strip())
    except Exception:
        log.exception("a routine that was tried failed")
        book.ran(routine, "it stopped part way")
        return refuse("it stopped part way. See the activity log.", 500)
    finally:
        running.discard(name)
    return {"said": said, "trouble": trouble.strip(), "done": [result for _, _, result in calls]}


# ---- activity ----

@router.get("/api/activity")
async def activity(request: Request, before: str = "", words: str = "", by: str = "", place: str | None = None):
    if before and not re.fullmatch(r"\d+(\.\d+)?", before):
        raise HTTPException(400, "That isn't an entry.")
    book = request.app.state.engines.activity
    found, more = await asyncio.to_thread(book.read, before, words[:200], by, place)
    return {"entries": found, "more": more, "days": book.days, "full": home_settings.FULL_DETAILS, "places": [link.name for link in request.app.state.links] + away_places(request.app.state)}


@router.delete("/api/activity")
async def clear_activity(request: Request):
    try:
        await asyncio.to_thread(request.app.state.engines.activity.clear)
    except OSError:
        log.exception("the activity log couldn't be cleared")
        return refuse("the log couldn't be cleared completely. Is one of its files open in another program?", 500)
    return {"ok": True}


async def tidy_up(engines):
    """Delete old days even when nobody says anything."""
    while True:
        try:
            await asyncio.to_thread(engines.activity.prune)
        except OSError:
            log.exception("the activity log couldn't be tidied up")
        await asyncio.sleep(3600)


# ---- settings ----

def _number(value, low, high, whole=False) -> bool:
    return isinstance(value, int if whole else (int, float)) and not isinstance(value, bool) and math.isfinite(value) and low <= value <= high


def settings_wrong(given: dict) -> str:
    """What is wrong with these changes, or nothing."""
    if unknown := set(given) - {"clock", "thinking", "voices", "activity_days", "activity_full_details", "research_minutes", "home", "assistant"}:
        return f"there is no setting called {', '.join(sorted(unknown))}."
    if "clock" in given and given["clock"] not in (12, 24):
        return "the clock can be 12 or 24."
    if "activity_days" in given and not _number(given["activity_days"], 0, home_settings.MOST_DAYS, whole=True):
        return f"the activity log can be kept for 0 to {home_settings.MOST_DAYS} days."
    _, low, high = home_settings.RESEARCH_LIMITS
    if "research_minutes" in given and not _number(given["research_minutes"], low, high, whole=True):
        return f"looking something up can take {low} to {high} minutes."
    if not isinstance(given.get("activity_full_details", False), bool):
        return "full details can be on or off."
    levels, voices = given.get("thinking", {}), given.get("voices", {})
    if not isinstance(levels, dict) or not all(k in home_settings.THINKING and v in home_settings.LEVELS for k, v in levels.items()):
        return "thinking can be none, low, medium or high."
    if not isinstance(voices, dict) or set(voices) - set(home_settings.VOICE_LIMITS):
        return "there is no voice setting like that."
    for name, value in voices.items():
        _, low, high = home_settings.VOICE_LIMITS[name]
        if not _number(value, low, high):
            return f"{name.replace('_', ' ')} should be a number from {low} to {high}."
    now = {**home_settings.VOICES, **voices}
    if now["mismatch"] > now["match"]:
        return "the score for someone else can't be above the score for a match."
    looks = given.get("assistant", {})  # for whom is switched on the Tasks page
    if not isinstance(looks, dict) or {"people", "off"} & looks.keys():
        return "that can't be changed here."
    for name, value in looks.items():
        if wrong := home_settings.assistant_wrong(name, value):
            return {"look_times": "give one to six times to look, such as 07:00.", "message_window": "the time for messages should start before it ends."}.get(name, wrong + ".")
    if (home := given.get("home")) is not None:
        if not isinstance(home, dict) or not _number(home.get("latitude"), -90, 90) or not _number(home.get("longitude"), -180, 180):
            return "latitude should be a number from -90 to 90, and longitude from -180 to 180."
        if not isinstance(home.get("city"), str) or not re.fullmatch(r"[\w .,'’()-]{1,60}", home["city"].strip()):
            return "the town needs a name of at most 60 letters."
    return ""


def settings_now() -> dict:
    home, exact = home_settings.HOME, home_settings.EXACT
    return {
        "clock": 24 if home_settings.CLOCK_24 else 12, "thinking": home_settings.THINKING, "voices": home_settings.VOICES,
        "activity_days": home_settings.ACTIVITY_DAYS, "activity_full_details": home_settings.FULL_DETAILS, "research_minutes": home_settings.RESEARCH_MINUTES,
        "assistant": {k: v for k, v in home_settings.ASSISTANT.items() if k not in ("people", "off")}, "home": home and {"latitude": exact[0], "longitude": exact[1], "city": home[2]},
        "limits": {**{k: list(v) for k, v in home_settings.VOICE_LIMITS.items()}, "activity_days": [7, 0, home_settings.MOST_DAYS], "research_minutes": list(home_settings.RESEARCH_LIMITS)},
    }


@router.get("/api/settings")
async def settings():
    return settings_now()


@router.put("/api/settings")
async def change_settings(request: Request):
    given = await body_of(request)
    if wrong := settings_wrong(given):
        return refuse(wrong)
    if "home" in given:  # to about a metre. It stays on this computer: only home_settings.HOME, which is rounded, is sent
        home = given.pop("home")
        given |= {"latitude": round(home["latitude"], 5), "longitude": round(home["longitude"], 5), "city": home["city"].strip()} if home else {
            "latitude": None, "longitude": None, "city": ""}
    try:
        home_settings.change(given)
    except (ValueError, OSError) as e:
        return refuse("nothing was saved, because settings.json has a mistake in it. Correct the file first." if isinstance(e, ValueError)
                      else "settings.json couldn't be saved.", 500)
    request.app.state.engines.apply_settings()
    return settings_now()


@router.post("/api/address")
async def address(request: Request):
    """Where an address, town or postal code is. Sends what was typed to OpenStreetMap, and keeps it nowhere."""
    text = str((await body_of(request)).get("text") or "").strip()[:200]
    if not text:
        return refuse("type an address, a town or a postal code.")
    try:
        found = await asyncio.to_thread(places.find_address, text)
    except Exception:  # not logged, because the message could hold the address
        return refuse("it couldn't be looked up. Is the internet working?", 502)
    if not found:
        return refuse("nothing was found. Try it without the apartment number, or only the street and the town.", 404)
    return {"found": found}


# ---- the voice ----

@router.get("/api/voices")
async def list_voices(request: Request):
    return {"now": request.app.state.engines.voice.name, "voices": [
        {"id": name, "name": voices.title(name), "about": kind.about, "here": voices.here(name), "megabytes": round(kind.size / 1e6, 1)} for name, kind in voices.VOICES.items()]}


@router.put("/api/voices/{name}")
async def choose_voice(name: str, request: Request):
    """Use this voice from now on, and download it first if needed. Sends nothing to the site but the request for the file."""
    if name not in voices.VOICES:
        raise HTTPException(404, "There is no such voice.")
    async with request.app.state.voice_lock:  # one at a time
        if not voices.here(name):
            try:
                await asyncio.to_thread(voices.download, name)
            except OSError:
                log.exception("a voice couldn't be downloaded")
                return refuse("the voice couldn't be downloaded, so the old one stays. Is the internet working?", 502)
        try:
            await request.app.state.engines.speak_with(name)
        except Exception:
            log.exception("a voice couldn't be used")
            return refuse("the voice couldn't be loaded, so the old one stays.", 500)
        try:
            home_settings.change({"speaking_voice": name})
            request.app.state.engines.apply_settings()  # it read the whole file again
        except (ValueError, OSError):
            return refuse("it speaks with this voice now, but settings.json couldn't be saved. After a restart it will be the old one again.", 500)
    return {"ok": True}


@router.get("/samples/{name}.mp3")
async def sample(name: str):
    if name not in voices.VOICES:
        raise HTTPException(404, "There is no such voice.")
    return FileResponse(WEB / "samples" / f"{name}.mp3", media_type="audio/mpeg")


# ---- status ----

def _model_ready() -> str:
    try:
        with urlopen(MODEL_HEALTH, timeout=2) as answer:
            return "ready" if json.load(answer).get("status") == "ok" else "starting"
    except Exception as e:
        return "starting" if getattr(e, "code", None) == 503 else "off"  # 503 while it loads


def _has(file: Path) -> bool:
    try:
        return file.stat().st_size > 0
    except OSError:
        return False


@router.get("/api/status")
async def status(request: Request):
    state, engines = request.app.state, request.app.state.engines
    waiting = timers.load()
    return {
        "model": await asyncio.to_thread(_model_ready), "started": state.started, "now": time.time(),
        "echos": [{"name": e.name, "address": e.host, "connected": e.writer is not None} for e in state.links],
        "voices": {"ready": engines.who is not None, "names": sorted(engines.who.known) if engines.who else []},
        "devices": [{"name": d.name if d.kind != "fan light" else d.where, "kind": d.kind} for d in engines.quick.names.devices] if engines.quick else [],
        "services": {
            "google_people": google_tools.people(), "google_shared": google_tools.TOKEN_FILE.exists(), "google_page": google_tools.page_person(),
            "web_search": _has(web_search.KEY_FILE), "hue": hue.paired(), "telegram": "Telegram" in away_places(state), "phone": "Phone" in away_places(state), "fans": bool(fans.load()), "weather": bool(home_settings.HOME),
        },
        "looks": {"people": home_settings.ASSISTANT["people"], "next": engines.looks.next_at(datetime.now()) if engines.looks else None},
        "timers": sum(i["kind"] == "timer" for i in waiting), "reminders": sum(i["kind"] == "reminder" for i in waiting),
        "routines": len(engines.routines.all()) if engines.routines else 0,
    }


# ---- the page itself. Last, because {name} fits anything ----

@router.get("/")
@router.get("/{name}")
async def page(name: str = ""):
    if name not in FILES:
        raise HTTPException(404, "There is no such page.")
    return FileResponse(WEB / FILES[name])
