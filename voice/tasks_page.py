"""The Tasks page: everybody's task lists. Like the other pages it has no sign-in, so anyone at this PC can read and change them (see admin.py).

By voice, a person's list opens only for their own voice.
"""

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

import google_tools
import home_settings
import tasks
from admin import body_of, refuse
from history import key_of

router = APIRouter()
SHOWN = ("id", "title", "state", "now", "due", "look_again", "closed", "history", "rev", "before_later", "expected", "done_when", "finds", "numbers", "artifacts")
ACTIONS = {"done", "dropped", "open", "waiting", "later", "edit", "delete", "find", "choose", "unfind", "write", "remove"}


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


def _whose(engines, who) -> str:
    if not isinstance(who, str) or who not in {p["key"] for p in people(engines)}:
        raise HTTPException(404, "There is no such list.")
    return who


async def _do(work, *given, **more):
    """Run a change, and tell the page plainly if it wasn't possible."""
    try:
        return await asyncio.to_thread(work, *given, **more)
    except tasks.Changed as e:
        return JSONResponse({"error": str(e), "now": e.now and {k: e.now[k] for k in SHOWN}}, 409)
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
    return {"people": choice, "who": who, "broken": broken, "can_look": bool(looking), "looking": busy, "tasks": [{k: t[k] for k in SHOWN} for t in tasks.in_order(found)]}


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
    done = await _do(tasks.change, _whose(request.app.state.engines, given.get("who")), number, given["action"], "page", given["rev"],
                     **{k: given[k] for k in ("title", "note", "due", "state", "until", "expected", "done_when", "numbers", "text", "detail", "link", "find", "artifact") if k in given})
    return done if isinstance(done, JSONResponse) else {"ok": True, "rev": done["rev"], "task": {k: done[k] for k in SHOWN}}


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
