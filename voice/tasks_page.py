"""The Tasks page: everybody's task lists. Like the other pages it has no sign-in, so anyone at this PC can read and change them (see admin.py).

By voice, a person's list opens only for their own voice.
"""

import asyncio
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

import google_tools
import home_settings
import tasks
import watches
import whats_new
from admin import body_of, refuse
from history import key_of

router = APIRouter()
SHOWN = ("id", "title", "state", "now", "due", "look_again", "closed", "history", "rev", "before_later", "expected", "done_when", "finds", "numbers", "artifacts", "amount", "question")
ACTIONS = {"done", "dropped", "open", "waiting", "later", "edit", "delete", "find", "choose", "unfind", "write", "remove", "split"}


def people(engines) -> list[dict]:
    """Whose list can be chosen. The shared one is offered while nobody has a voice profile, or while something is on it."""
    known = {key_of(p): p for p in (engines.who.known if engines.who else ())}
    for key in tasks.lists():  # also of someone whose voice profile is gone
        if key != tasks.HOME:
            known.setdefault(key, key.replace("-", " ").title())
    found = [{"key": k, "name": n} for k, n in sorted(known.items())]
    try:
        shared = not known or bool(tasks.load(tasks.HOME))
    except tasks.Refused:
        shared = True
    return found + ([{"key": tasks.HOME, "name": "Everyone at home"}] if shared else [])


def shown(task: dict) -> dict:
    joined = task["joined"] and [t["title"] for t in task["joined"]["tasks"]]
    return {**{k: task[k] for k in SHOWN}, "joined": joined, "fresh": tasks.is_news(task)}


def _looks(engines, who: str) -> dict | None:
    """What the looks at email and the calendar did for this person, for the page."""
    if not engines.looks:
        return None
    on = who in home_settings.ASSISTANT["people"]
    found = {"on": on, "account": bool(engines.looks.file_of(who)), "running": engines.looks.now == who or who in engines.looks.wanted or any(w == who for w, _ in engines.looks.anyway),
             "next": engines.looks.next_at(datetime.now()) if on else None, "broken": False}
    try:
        state = whats_new.load(who)
    except whats_new.Unreadable:
        return {**found, "broken": True}
    try:
        titles = {t["id"]: t["title"] for t in tasks.load(who) if t["state"] not in tasks.CLOSED}
    except tasks.Refused:
        titles = {}
    doubts = [{"id": d["id"], "one": titles[d["one"]], "other": titles[d["other"]]} for d in state["doubts"] if d["one"] in titles and d["other"] in titles]
    return {**found, "doubts": doubts, "used": state["began"] is not None, "last": state["last"], "trouble": state["trouble"] and whats_new.in_words(state, date.today()),
            "news": [{**{k: n[k] for k in ("id", "at", "sender", "told")}, "text": whats_new.spoken(n["text"], date.today())} for n in reversed(state["news"])], "aside": state["aside"][::-1], "unread": state["unread"][::-1],
            "ignored": state["ignored"], "log": state["looks"][:-31:-1], "messages": state["messages"][:-31:-1]}


def _whose(engines, who) -> str:
    if not isinstance(who, str) or who not in {p["key"] for p in people(engines)}:
        raise HTTPException(404, "There is no such list.")
    return who


async def _do(work, *given, **more):
    """Run a change, and tell the page plainly if it wasn't possible."""
    try:
        return await asyncio.to_thread(work, *given, **more)
    except tasks.Changed as e:
        return JSONResponse({"error": str(e), "now": e.now and shown(e.now)}, 409)
    except tasks.Refused as e:
        return refuse(str(e))
    except OSError:
        return refuse("the list couldn't be saved.", 500)


@router.get("/api/tasks")
async def see(request: Request, who: str = ""):
    choice = await asyncio.to_thread(people, request.app.state.engines)
    keys = [p["key"] for p in choice]
    if who not in keys:
        first = [key_of(google_tools.page_person() or ""), key_of(home_settings.PAGE_PERSON)]
        who = next((k for k in first if k in keys), keys[0])
    try:
        found, broken = await asyncio.to_thread(tasks.load, who), None
    except tasks.Unreadable:
        found, broken = [], {"copy": await asyncio.to_thread(tasks.backup_day, who)}
    except tasks.Refused as e:
        return refuse(str(e), 503)
    looking = request.app.state.engines.looking
    busy = [job.keep[1]["id"] for job in looking.jobs if job.keep and job.keep[0] == who] if looking else []
    return {"people": choice, "who": who, "broken": broken, "can_look": bool(looking), "looking": busy, "tasks": [shown(t) for t in tasks.in_order(found)],
            "looks": await asyncio.to_thread(_looks, request.app.state.engines, who), "watches": await asyncio.to_thread(_watches, who)}


def _watches(who: str) -> list[dict] | None:
    """None if they can't be read."""
    try:
        return [watches.shown(w) for w in watches.load(who)]
    except tasks.Refused:
        return None


@router.post("/api/watches/{number}")
async def watch(number: int, request: Request):
    """Something that it keeps an eye on (watches.py). Number 0 makes a new one."""
    given = await body_of(request)
    who, action, url = _whose(request.app.state.engines, given.get("who")), given.get("action"), given.get("url") or ""
    if not isinstance(action, str) or not isinstance(url, str):
        return refuse("the page sent something that isn't possible. Reload it.", 400)
    done = await _do(watches.start_over, who) if action == "start over" else await _do(watches.act, who, number, action, url) if number else await _do(watches.add, who, given.get("title"), 1, "page")
    return done if isinstance(done, JSONResponse) else {"ok": True}


@router.post("/api/tasks")
async def add(request: Request):
    given = await body_of(request)
    done = await _do(tasks.add, _whose(request.app.state.engines, given.get("who")), given.get("title"), given.get("note"), given.get("due"), given.get("state") or "open", "page", given.get("until"))
    return done if isinstance(done, JSONResponse) else {"ok": True, "id": done["id"]}


@router.put("/api/tasks/{number}")
async def change(number: int, request: Request):
    given = await body_of(request)
    if not isinstance(given.get("action"), str) or given["action"] not in ACTIONS or type(given.get("rev")) is not int:
        return refuse("the page sent something that isn't possible. Reload it.", 400)
    if given["action"] == "split":
        done = await _do(tasks.split, _whose(request.app.state.engines, given.get("who")), number, "page")
        return done if isinstance(done, JSONResponse) else {"ok": True}
    done = await _do(tasks.change, _whose(request.app.state.engines, given.get("who")), number, given["action"], "page", given["rev"],
                     **{k: given[k] for k in ("title", "note", "due", "state", "until", "expected", "done_when", "numbers", "text", "detail", "link", "find", "artifact", "on") if k in given})
    return done if isinstance(done, JSONResponse) else {"ok": True, "rev": done["rev"], "task": shown(done)}


@router.post("/api/tasks/{number}/look")
async def look(number: int, request: Request):
    """Look something up for this task, in the background. What it finds is saved with it."""
    given, engines = await body_of(request), request.app.state.engines
    who, question = _whose(engines, given.get("who")), given.get("question")
    if not isinstance(question, str) or not 3 <= len(question := " ".join(question.split())) <= 300:
        return refuse("write what to look up, in up to 300 characters.")
    try:
        task = next((x for x in await asyncio.to_thread(tasks.load, who) if x["id"] == number), None)
    except tasks.Refused as e:
        return refuse(str(e))
    if not task or not engines.looking:
        return refuse("this task isn't there any more." if not task else "nothing can be looked up here.", 404)
    wrong = engines.looking.look_for_page(who, task, question)
    return refuse(wrong, 409) if wrong else {"ok": True}


@router.post("/api/tasks/move")
async def move(request: Request):
    """Everything on the shared list becomes one person's."""
    given, engines = await body_of(request), request.app.state.engines
    done = await _do(tasks.move, tasks.HOME, _whose(engines, given.get("to")))
    return done if isinstance(done, JSONResponse) else {"ok": True, "moved": done}


@router.post("/api/tasks/restore")
async def restore(request: Request):
    done = await _do(tasks.restore, _whose(request.app.state.engines, (await body_of(request)).get("who")))
    return done if isinstance(done, JSONResponse) else {"ok": True}


# ---- the looks at email and the calendar (looks.py) ----

@router.put("/api/looks")
async def switch(request: Request):
    """On or off for one person. It is on from when they connect Google."""
    given, engines = await body_of(request), request.app.state.engines
    who, on = _whose(engines, given.get("who")), given.get("on")
    if not isinstance(on, bool) or not engines.looks:
        return refuse("this isn't possible here.", 400)
    if on and not engines.looks.file_of(who):
        return refuse("connect a Google account first, with Connect Google on the PC.")
    try:
        engines.looks.switch(who, on)
    except (ValueError, OSError):
        return refuse("settings.json couldn't be saved. There may be a mistake in it.", 500)
    if on:
        engines.looks.wanted[who] = "asked"
    else:
        engines.looks.wanted.pop(who, None)
        engines.looks.retry.pop(who, None)
    return {"ok": True}


@router.post("/api/looks/{what}")
async def about_looks(what: str, request: Request):
    """now: look right away. anyway: look at an email that was set aside. clear: take it off that list. seen: all news was read here.
    same and apart: whether two tasks are one. ignore and heed: the list of what to leave out. over: start again after the notes were damaged. forget: delete everything, also the tasks."""
    given, engines = await body_of(request), request.app.state.engines
    who, number = _whose(engines, given.get("who")), given.get("id")
    if not engines.looks:
        return refuse("this isn't possible here.", 400)
    if what in ("now", "anyway") and who not in home_settings.ASSISTANT["people"]:
        return refuse("switch it on first.")

    def clear():
        with whats_new.changing(who) as state:
            state["cleared"] = [*state["cleared"], number][-200:]
            for kind in ("aside", "unread"):
                state[kind] = [x for x in state[kind] if x["id"] != number]

    def seen():
        with whats_new.changing(who) as state:
            for x in (*state["news"], *state["aside"], *state["unread"]):
                x["told"] = True
        tasks.told(who, {t["id"]: t["news"] for t in tasks.load(who) if tasks.is_news(t)}, "page")

    def forget():
        if who in home_settings.ASSISTANT["people"]:
            engines.looks.switch(who, False)
        engines.looks.forget(who)
        whats_new.forget(who)

    try:
        if what == "now":
            engines.looks.ask(who)
        elif what == "anyway":
            if (who, number) not in engines.looks.anyway:
                engines.looks.anyway.append((who, number))
        elif what == "ignore":
            words, address = given.get("words") or "", given.get("address") or ""
            if not isinstance(words, str) or not isinstance(address, str):
                return refuse("write a name.", 400)
            await asyncio.to_thread(whats_new.ignore, who, words, address, "page")
        elif what in ("same", "apart"):
            doubt = next((d for d in (await asyncio.to_thread(whats_new.load, who))["doubts"] if d["id"] == number), None)
            if doubt:
                await asyncio.to_thread(whats_new.settle, who, what, doubt, "page")
        elif what == "heed" and type(number) is int:
            await asyncio.to_thread(whats_new.heed, who, "", number)
        elif work := {"clear": clear, "seen": seen, "forget": forget, "over": lambda: whats_new.start_over(who)}.get(what):
            await asyncio.to_thread(work)
        else:
            raise HTTPException(404, "There is no such thing.")
    except whats_new.Unreadable:
        return refuse("the notes about your email can't be read. Start them over first.")
    except tasks.Refused as e:
        return refuse(str(e))
    except (OSError, ValueError):
        return refuse("it couldn't be saved.", 500)
    return {"ok": True}
