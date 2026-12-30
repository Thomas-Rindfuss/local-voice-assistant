"""The task list by voice: the tools for the model, and the two sentences that need no model.

Code finds the task from the user's own words, as with device names, and works out the date. Whose list it is, is decided by the voice server
before each request (see use()), never by the model.
"""

import re
from datetime import date, timedelta
from difflib import SequenceMatcher

from strands import tool

import tasks
from history import _words

MOST_SAID = 12  # tasks in one answer
SMALL = set("a an the my our your i to of for in on at and or is it that this one thing task item todo do list from about with me we please".split())
_asked = {"list": tasks.HOME, "why": ""}  # whose list the current request may use, or why none, in words for the user. Requests are handled one at a time


def use(who: str | None, why="") -> None:
    """who is None if it isn't clear whose list it would be, and why tells the user so."""
    _asked.update(list=who, why=why)


def _whose() -> str:
    if not _asked["list"]:
        raise tasks.Refused("Tell the user this: " + (_asked["why"] or "I don't know whose task list this would be."))
    return _asked["list"]


def _safely(work):
    try:
        return work()
    except tasks.Refused as e:
        return f"Nothing changed: {e}"


def _date(text: str, what: str, end=True) -> date:
    try:
        return tasks.day_of(text, end=end)
    except ValueError:
        raise tasks.Refused(f"“{text[:40]}” isn't a day I understand. Ask the user which day {what}.") from None


def _name(task: dict) -> str:
    """Enough to tell two tasks with the same title apart."""
    return ", ".join(p for p in (task["title"], tasks.due_words(task)) if p)


def _coming(day: date | None) -> date | None:
    if day and day < date.today():
        raise tasks.Refused("that day has passed. Ask which day they mean.")
    return day


def find(items: list[dict], which: str) -> tuple[list[dict], bool]:
    """(the tasks that are meant, whether that is certain)."""
    wanted = _words(which) - SMALL or _words(which)
    if not wanted:
        return [], False
    said = which.strip(" .").lower()
    for same in (lambda t: said in (t["title"].lower(), _name(t).lower()), lambda t: _words(t["title"]) - SMALL == wanted):  # "the water bill" before "Dispute the water bill"
        if len(exact := [t for t in items if same(t)]) == 1:
            return exact, True
    scores = []
    for t in items:
        title, note = _words(t["title"]) - SMALL, _words(t["now"])
        near = sum(1 if w in title else .9 if any(len(w) > 3 and SequenceMatcher(None, w, x).ratio() > .8 for x in title) else .5 if w in note else 0 for w in wanted)
        scores.append((near / len(wanted), t))
    best = max((s for s, _ in scores), default=0)
    if best == 1:  # every word they said is in its title. A word that only sounds like it isn't certain: Maria and Marian
        return [t for s, t in scores if s == 1], True
    return [t for s, t in sorted(scores, key=lambda x: -x[0]) if s >= .3][:4], False


def _one(who: str, which: str, closed: bool) -> dict:
    items = tasks.load(who)
    first = [t for t in items if (t["state"] in tasks.CLOSED) == closed]
    found, sure = find(first, which)
    if not sure:
        others, also = find([t for t in items if t not in first], which)
        if also and len(others) == 1:
            return others[0]
    if sure and closed:
        return max(found, key=lambda t: t["closed"] or "")  # "put it back" is about the last one
    if sure and len({_name(t).lower() for t in found}) == 1:
        return found[0]
    if sure:
        raise tasks.Refused("several tasks fit. Ask which one they mean: " + "; ".join(_name(t) for t in found[:6]) + ".")
    near = found or tasks.in_order(first)[:10]
    if not near:
        raise tasks.Refused("there is no such task, because the list is empty." if not closed else "there is no closed task like that.")
    raise tasks.Refused("no task has those words. " + ("These are a little like it: " if found else "These are on the list: ") + "; ".join(_name(t) for t in near)
                        + ". If one of them is clearly what they mean, try again with its title. Otherwise ask.")


@tool
def add_task(title: str, due: str = "", note: str = "", waiting: bool = False) -> str:
    """Put something on the user's task list: something to do, to buy, to keep track of, or that they are waiting for.
    Use it when no time of day is given. A task doesn't ring: for "remind me at five" use set_reminder. One call for each separate thing.

    Args:
        title: What it is, in a few words, without the date, e.g. "Call the electrician" or "Desk repair"
        due: The day it should be done or is expected, in the user's own words, e.g. "Friday", "in two weeks" or "January 9". Empty if they gave none.
        note: Anything else they said about it, such as an amount or a time of day
        waiting: True if somebody else has to do something, such as a delivery, a repair or an answer
    """
    def work():
        who, day = _whose(), _date(due, "it is for") if due.strip() else None
        _coming(day)
        same = next((t for t in tasks.load(who) if t["state"] not in tasks.CLOSED and t["title"].lower() == " ".join(title.split()).strip(" .").lower()), None)
        if same:
            old = same["now"]
            new = {**({"due": day} if day else {}), **({"note": f"{old.rstrip('.')}. {note}" if old else note} if note.strip() and note.strip().lower() not in old.lower() else {}),
                   **({"state": "waiting"} if waiting and same["state"] == "open" else {})}
            if not new:
                return f"It is already on the list: {tasks.describe(same)}."
            return f"It was already on the list, and is updated: {tasks.describe(tasks.change(who, same['id'], 'edit', **new))}."
        return f"Added to the task list: {tasks.describe(tasks.add(who, title, note, day, 'waiting' if waiting else 'open'))}."

    return _safely(work)


@tool
def see_tasks(about: str = "", days: int = 0, closed: bool = False) -> str:
    """Look at the user's task list: what they have to do, what they are waiting for, and how one of those stands.
    Look again each time they ask, because the list can change in between.

    Args:
        about: Words for one task or subject, e.g. "desk repair". Leave empty for the whole list.
        days: Only what is due within this many days, today included: 1 for today, 7 for this week. 0 for everything.
        closed: True for what was finished or dropped lately
    """
    def work():
        items = tasks.load(_whose())
        if about.strip():
            found, sure = find(items, about)
            if not found:
                return "There is nothing about that on the list."
            return ("" if sure else "Nothing fits exactly. The nearest: ") + ". ".join(
                tasks.describe(t) + ". " + "; ".join(f"{h['at'][:10]}: {h['what']}" for h in t["history"][-4:]) for t in found[:5]) + "."
        if closed:
            done = sorted((t for t in items if t["state"] in tasks.CLOSED), key=lambda t: t["closed"] or "", reverse=True)[:MOST_SAID]
            return "Closed lately: " + "; ".join(tasks.describe(t) for t in done) + "." if done else "Nothing was finished or dropped lately."
        return listing(items, days)

    return _safely(work)


@tool
def change_task(which: str, action: str, day: str = "", title: str = "", note: str = "") -> str:
    """Change a task that is on the user's list. Code finds it from the words, so don't look it up first.

    Args:
        which: The task, in the user's words or by its title, e.g. "the water bill". Never a guess: if they say "that one", use the title of the one just talked about
        action: "done" when it is finished, paid or has arrived; "drop" when they don't want it on the list any more; "later" only when they don't want to hear of it until a day, as in "ask me about it again on Friday";
            "waiting" when somebody else has to act now; "reopen" to put it back;
            "edit" to change the day it is due, as in "move it to Monday", or its title or note
        day: With "later" the day it should come back, with "edit" or "waiting" the day it is due or promised, in the user's own words. "none" takes the day off.
        title: Only with "edit", a new title
        note: Something to write with it, such as "they promised it by Friday". It takes the place of the old note.
    """
    def work():
        who, wanted = _whose(), action.strip().lower()
        what = {"done": "done", "finished": "done", "drop": "dropped", "dropped": "dropped", "delete": "dropped", "later": "later", "waiting": "waiting", "reopen": "open",
                "open": "open", "edit": "edit"}.get(wanted)
        if not what:
            raise tasks.Refused("action must be done, drop, later, waiting, reopen or edit.")
        given = {"note": note} if note.strip() else {}
        if what == "later":
            if not day.strip():
                raise tasks.Refused("ask the user until which day.")
            given["until"] = _date(day, "it should come back", end=False)
        elif what in ("edit", "waiting", "open"):
            given |= {"title": title} if title.strip() and what == "edit" else {}
            if day.strip():
                given["due"] = None if day.strip().lower() in ("none", "no date", "no day") else _coming(_date(day, "it is for"))
            if what == "edit" and not given:
                raise tasks.Refused("say what should change: day, title or note.")
        task = _one(who, which, closed=what == "open")
        was = task["rev"]
        if what in ("edit", "later") and task["state"] in tasks.CLOSED:
            return f"Nothing changed: {task['title']} is closed. Ask whether to put it back first."
        new = tasks.change(who, task["id"], "edit", **given, **({} if what == "edit" else {"state": what}))
        return f"{'Done' if new['rev'] > was else 'It was like that already'}: {tasks.describe(new)}."

    return _safely(work)


def listing(items: list[dict], days: int = 0) -> str:
    """What is on the list, in plain sentences that can be read out as they are."""
    today = date.today()
    shown = tasks.in_order([t for t in items if t["state"] in tasks.ACTIVE and (not days or t.get("due") and t["due"] < str(today + timedelta(days=max(1, days))))])
    later = sum(t["state"] == "later" for t in items)
    if not shown:
        rest = sum(t["state"] in tasks.ACTIVE for t in items)
        if days and rest:
            return f"Nothing is due {'today' if days == 1 else 'by then'}. {rest} other task{'s are' if rest > 1 else ' is'} on the list."
        return "Your task list is empty." + (f" {later} {'are' if later > 1 else 'is'} hidden until later." if later else "")
    out, count = [], len(shown)
    for state, start in (("open", "To do"), ("waiting", "Waiting for someone else")):
        if some := [t for t in shown[:MOST_SAID] if t["state"] == state]:
            out.append(f"{start}: " + "; ".join(tasks.describe({**t, "state": "open"}) for t in some) + ".")
    return " ".join([f"You have {count} task{'s' * (count > 1)}{' due' if days else ''}.", *out, *([f"And {count - MOST_SAID} more."] if count > MOST_SAID else [])])


# ---- two sentences without the model ----

_LIST = r"(?:(?:my |our |the )?(?:to[- ]?do|task)s? list|(?:my|our) (?:tasks|to[- ]?do'?s))"
_ADD = re.compile(rf"(?:please )?(?:add|put) (?P<what>.{{3,80}}?) (?:to|on|onto|in) {_LIST}(?: please)?", re.I)
_SEE = re.compile(rf"(?:please )?(?:(?:what(?:'s| is| are|s)|read(?: me)?|show me|tell me|list)(?: (?:on|in))? {_LIST}|do i have any (?:tasks|to[- ]?dos))(?: please)?", re.I)
# A date, a time, a second thing or a reference to something said before is for the model
_MORE = re.compile(r"[\d,;]|\b(?:and|then|by|due|until|on|in|at|before|after|today|tonight|tomorrow|next|weeks?|weekend|months?|years?|\w*day|morning|noon|afternoon|evening|night|hours?|minutes?|"
                   r"it|that|this|them|these|those|something|(?:a |an |the |my )?(?:new |another |other )?(?:tasks?|items?|things?|notes?|comments?)|" + "|".join([*tasks.MONTHS, *(m[:3] for m in tasks.MONTHS), "sept",
                   *tasks.ORDINALS]) + r")\b", re.I)


def parse(text: str) -> tuple | None:
    """("add", title) or ("see",), or None to leave it to the model."""
    text = " ".join(text.replace("’", "'").split()).strip(" .!?,")
    if _SEE.fullmatch(text):
        return ("see",)
    if (m := _ADD.fullmatch(text)) and not _MORE.search(m["what"]):
        return "add", m["what"]
    return None


def run(action: tuple) -> tuple[str, dict, str, str]:
    """(tool, what it was given, its result, what to say)."""
    if not _asked["list"]:
        return "see_tasks" if action[0] == "see" else "add_task", {}, f"Nothing changed: {_asked['why']}", _asked["why"]
    if action[0] == "see":
        result = see_tasks()
        return "see_tasks", {}, result, result.removeprefix("Nothing changed: ")
    result = add_task(title=action[1])
    title = action[1][:1].upper() + action[1][1:]
    return "add_task", {"title": action[1]}, result, f"{title} is on your list." if result.startswith("Added") else \
        f"{title} is on your list already." if result.startswith("It is already") else result.removeprefix("Nothing changed: ")


TOOLS = [add_task, see_tasks, change_task]
LOOK = [see_tasks]  # for a step of a routine
