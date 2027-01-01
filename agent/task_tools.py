"""The task list by voice: the tools for the model, and the few sentences that need no model.

Code finds the task from the user's own words, as with device names, and works out the date. Whose list it is, is decided by the voice server
before each request (see use()), never by the model.
"""

import re
import threading
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from strands import tool

import home_settings
import tasks
import timers
import watches
import whats_new
from guard import FROM_OUTSIDE
from history import _words

MOST_SAID = 12  # tasks in one answer
SMALL = set("a an the my our your i to of for in on at and or is it that this one thing task item todo do list from about with me we please".split())
_asked = {"list": tasks.HOME, "why": ""}  # whose list the current request may use, or why none, in words for the user. Requests are handled one at a time


answered = lambda who: set()  # the email conversations that they answered lately. Set by the voice server, like the next one
look = lambda who: "That only works while the voice server runs."
_heard = []  # (whose list, what counts as told once this reply was heard), of the present request


def take_heard() -> list:
    found, _heard[:] = _heard[:], []
    return found


def _plain(task: dict) -> str:
    """The task after a change, without a stranger's words, so that the same request can go on changing things."""
    return tasks.describe({**task, "now": ""} if tasks.outside(task) else task)


def _marked(text: str, shown: list[dict]) -> str:
    return text + (f" {FROM_OUTSIDE}" if any(tasks.outside(t) and t["now"] for t in shown) else "")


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
def add_task(title: str, due: str = "", note: str = "", waiting: bool = False, expected: str = "") -> str:
    """Put something on the user's task list: something to do, to buy, to keep track of, or that they are waiting for.
    Use it when no time of day is given. A task doesn't ring: for "remind me at five" use set_reminder. One call for each separate thing.

    Args:
        title: What it is, in a few words, without the date, e.g. "Call the electrician" or "Desk repair"
        due: The day it should be done or is expected, in the user's own words, e.g. "Friday", "in two weeks" or "January 9". Empty if they gave none.
        note: Anything else they said about it, such as an amount or a time of day
        waiting: True if somebody else has to do something, such as a delivery, a repair or an answer
        expected: Only if something happens on that day: what, in one to three words, such as "delivery" or "visit"
    """
    def work():
        who, day = _whose(), _date(due, "it is for") if due.strip() else None
        _coming(day)
        same = next((t for t in tasks.load(who) if t["state"] not in tasks.CLOSED and t["title"].lower() == " ".join(title.split()).strip(" .").lower()), None)
        if same:
            old = "" if tasks.outside(same) else same["now"]  # an email's words don't become theirs. They stay in the history
            new = {**({"due": day} if day else {}), **({"note": f"{old.rstrip('.')}. {note}" if old else note} if note.strip() and note.strip().lower() not in old.lower() else {}),
                   **({"state": "waiting"} if waiting and same["state"] == "open" else {}),
                   **({"expected": expected} if day and expected.strip() else {})}
            if not new:
                return f"It is already on the list: {_plain(same)}."
            return f"It was already on the list, and is updated: {_plain(tasks.change(who, same['id'], 'edit', **new))}."
        return f"Added to the task list: {tasks.describe(tasks.add(who, title, note, day, 'waiting' if waiting else 'open', expected=expected if day else ''))}."

    return _safely(work)


@tool
def see_tasks(about: str = "", days: int = 0, closed: bool = False, options: bool = False, report: str = "") -> str:
    """Look at the user's task list: what they have to do, what they are waiting for, and how one of those stands: what became known,
    order numbers, what was looked up and saved for it. For "what's happening with the chair?" look here first, before email.
    Look again each time they ask, because the list can change in between.

    Args:
        about: Words for one task or subject, e.g. "desk repair". Leave empty for the whole list.
        days: Only what is due within this many days, today included: 1 for today, 7 for this week. 0 for everything.
        closed: True for what was finished or dropped lately
        options: True with about, if they ask what was found, saved or chosen for that task, or where to buy it. After that you can only note which one they choose
        report: With about, to hear what a report or note says that is kept with that task: words for it, e.g. "steel frame", or "last"
    """
    def work():
        items = tasks.load(_whose())
        if about.strip():
            found, sure = find(items, about)
            if not found:
                return "There is nothing about that on the list."
            going = [t for t in found if t["state"] not in tasks.CLOSED] or found  # not last month's water bill, if there is a new one
            if len(going) > 3 or not sure:
                return _marked(("" if sure else "Nothing fits exactly. The nearest: ") + "; ".join(tasks.describe(t) for t in going[:5]) + ".", going[:5])
            if report.strip():
                said = [_report(t, report) for t in going if t["artifacts"] or len(going) == 1]
                return ("\n".join(words for words, _ in said)[:6000] + (f" {FROM_OUTSIDE}" if any(outside for _, outside in said) else "")) if said else "Nothing is kept with those tasks."
            told = [tasks.in_full(t, options=options) for t in going]
            return " ".join(words for words, _ in told) + (f" {FROM_OUTSIDE}" if any(outside for _, outside in told) else "")
        if closed:
            done = sorted((t for t in items if t["state"] in tasks.CLOSED), key=lambda t: t["closed"] or "", reverse=True)[:MOST_SAID]
            return _marked("Closed lately: " + "; ".join(tasks.describe(t) for t in done) + ".", done) if done else "Nothing was finished or dropped lately."
        return _marked(listing(items, days), [t for t in items if t["state"] in tasks.ACTIVE])

    return _safely(work)


@tool
def update_task(which: str, now: str = "", day: str = "", expected: str = "", waiting: bool = False, number: str = "", choice: str = "", keep_note: str = "", look_on: str = "") -> str:
    """Write down what is new about a task on the user's list that isn't finished yet, so that it knows how things stand: it was ordered,
    somebody promised something, an offer came in, there is an order number, or they decided on one of the saved options.
    Code finds the task from the words. Only for what the user just told you. For something that isn't on the list yet, use add_task.

    Args:
        which: The task, in the user's words or by its title, e.g. "the desk chair"
        now: How things stand now, in one short sentence without the date, such as "Ordered, 72 dollars". It takes the place of the last one, which stays in the history
        day: The next day that matters, in the user's own words, such as "January 8". "none" takes it off
        expected: What should happen on that day, in one to three words, such as "delivery" or "visit"
        waiting: True if it is somebody else's turn now, such as after ordering
        number: An order, booking or case number
        choice: The saved option they decided on: its number in the list, such as "2", or its name
        keep_note: Something of their own to keep with the task that isn't how it stands, such as measurements or a phone number
        look_on: Only if they ask you to look or check on a certain day whether there is news, as in "see on January 8 whether it came": that day. You then look in their email that day and tell them
    """
    def work():
        who, given = _whose(), {}
        if now.strip():
            given["note"] = now
        if day.strip():
            given["due"] = None if day.strip().lower() in ("none", "no date", "no day") else _coming(_date(day, "it is expected"))
        if expected.strip() and given.get("due", True):
            given["expected"] = expected
        task = _one(who, which, closed=False)
        if task["state"] in tasks.CLOSED:
            return f"Nothing changed: {task['title']} is closed. Ask whether to put it back first."
        if "expected" in given and not (given.get("due") or task["due"]):
            del given["expected"]  # it belongs to a day
        if number.strip():
            given["numbers"] = [*task["numbers"], number]
        if waiting and task["state"] != "waiting":
            given["state"] = "waiting"
        elif task["state"] == "later" and given.get("due"):
            given["state"] = task["before_later"] or "open"  # it goes on, so it isn't hidden any more
        option = _option(task, choice) if choice.strip() else None
        if option:
            given["choose"] = option["id"]
        if keep_note.strip():
            given["keep_note"] = keep_note  # with the rest, so that all of it is saved or nothing
        if look_on.strip():
            given["look"] = {"title": f"is there news about {task['title']}?", "on": str(_coming(_date(look_on, "you should look", end=False)))}
        if not given:
            raise tasks.Refused("say what is new.")
        was, new = task["rev"], task
        if given:
            new = tasks.change(who, task["id"], "edit", **given)
        chosen = f" Chosen: {option['what']}." + (f" {FROM_OUTSIDE}" if option["outside"] else "") if option else ""
        later = f" You will look on {tasks.timers.day_name(date.fromisoformat(given['look']['on']))}, and they hear about it when they ask what's new." if "look" in given else ""
        if later and who not in home_settings.ASSISTANT["people"]:
            later += " But tell them that this only happens once a Google account is connected and the looks are switched on, on the Tasks page."
        return f"{'Done' if new['rev'] > was else 'It was like that already'}: {_plain(new)}.{later}{chosen}"

    return _safely(work)


def _report(task: dict, words: str) -> tuple[str, bool]:
    """What the report or note says that is meant, and whether a stranger wrote it."""
    kept, wanted = [a for a in task["artifacts"] if a["kind"] != "look"], _words(words) - SMALL - {"report", "note", "last", "latest", "research"}
    if not kept:
        return f"No report or note is kept with {task['title']}.", False
    fits = {a["id"]: len(wanted & _words(" ".join([a["title"], a.get("question", ""), a.get("text", ""), *(p["text"] for p in a.get("points", []))]))) for a in kept}
    best = max(fits.values())
    found = [a for a in kept if best and fits[a["id"]] == best][-1:] or (kept[-1:] if not wanted or len(kept) == 1 else [])
    if not found:
        return tasks.in_full(task)  # which there are
    return tasks.in_report(found[0]), found[0]["outside"]


def _option(task: dict, choice: str) -> dict:
    """The saved option that is meant: "2", "the second one" or "the one from Northwind"."""
    finds, words = task["finds"], choice.lower().strip(" .")
    if not finds:
        raise tasks.Refused("nothing is saved with that task yet, so there is nothing to choose from.")
    plain = re.sub(r"^(?:the |option |number |no\. ?|#)+|(?: one| option)$", "", words).strip()
    number = int(plain) if plain.isdigit() else tasks.ORDINALS.get(plain) or tasks.NUMBERS.get(plain) or (len(finds) if plain == "last" else 0)
    if number:
        if 0 < number <= len(finds):
            return finds[number - 1]
    else:
        wanted = _words(plain) - SMALL
        fit = [f for f in finds if wanted and wanted <= _words(f"{f['what']} {f['site']} {f['site'].split('.')[0]}")]
        if len(fit) == 1:
            return fit[0]
    raise tasks.Refused("it isn't clear which saved option they mean. Ask. They are: " + "; ".join(f"{i}. {f['what']}" for i, f in enumerate(finds, 1)) + "."
                        + (f" {FROM_OUTSIDE}" if any(f["outside"] for f in finds) else ""))


_CHOOSING = set("buy get find order choose pick look new good best cheap cheapest research compare place places shop shops store stores option options price prices review reviews".split())
_ASKING = set("where can could who what which how much many should would will under over than less more near any some there are be does have has i'm im need want hire".split())
_picking = threading.Lock()  # the model can ask for two lookups at once


def can_keep() -> None:
    """Raises Refused if there is no list for whoever asks, or it can't be read."""
    tasks.load(_whose())


def _stem(word: str) -> str:
    """Batteries and battery, shelves and shelf, boxes and box. _words took the last s off already."""
    return re.sub(r"(?<=[xhs])e$", "", re.sub(r"[vf]e$", "f", re.sub(r"ie$", "y", word))).rstrip("s") if len(word) > 3 else word


def _about(words: str) -> set[str]:
    return {_stem(w) for w in _words(words) - SMALL - _CHOOSING}


def for_lookup(which: str, title: str = "", question: str = "", start_new: bool = False) -> tuple[str, dict]:
    """The list and the task that something is looked up for: the one that is about the same thing, or a new one, which has "new" in it.
    If others are only a little like it, such as "Buy a desk" for a desk chair, the model says which. All of it before anything from the web is read."""
    with _picking:
        who = _whose()
        going = [t for t in tasks.load(who) if t["state"] not in tasks.CLOSED]
        said = which.strip(" .").lower()
        found = [t for t in going if said in (t["title"].lower(), _name(t).lower())]
        for wanted in (_about(which), _about(title)):
            found = found or [t for t in going if wanted and _about(t["title"]) == wanted]  # "Buy a desk lamp" is "Get a lamp for the desk"
        if found and len({_name(t).lower() for t in found}) == 1:
            return who, found[-1]
        if not start_new:
            wanted = _about(f"{which} {title} {question}") - _ASKING
            near = found or sorted((t for t in going if _about(t["title"]) & wanted), key=lambda t: -len(_about(t["title"]) & wanted))
            if near:
                raise tasks.Refused("first choose where to keep it. On the list are: " + "; ".join(_name(t) for t in near[:6]) + ". If one of these is for the same thing or the same job, use this tool again "
                                    "now, with its whole title as which. If none is, use it again now with start_new=True. Only ask the user if two of them fit equally well.")
        return who, {**tasks.add(who, title if title.strip() else which), "new": True}


@tool
def change_task(which: str, action: str, day: str = "", title: str = "", note: str = "") -> str:
    """Finish, drop, postpone or put back a task on the user's list, or change its title or day. Code finds it from the words, so don't look it up first.
    For news about a task that goes on, such as "I ordered it", use update_task.
    If they say they did what the title says, such as "I called the plumber" for "Call the plumber", it is done: don't ask.

    Args:
        which: The task, in the user's words or by its title, e.g. "the water bill". Never a guess: if they say "that one", use the title of the one just talked about
        action: "done" when it is finished, paid or has arrived; "drop" when they don't want it on the list any more; "later" only when they don't want to hear of it until a day, as in "ask me about it again on Friday";
            "reopen" to put it back;
            "edit" to change the day it is due, as in "move it to Monday", or its title or note
        day: With "later" the day it should come back, with "edit" the day it is due, in the user's own words. "none" takes the day off.
        title: Only with "edit", a new title
        note: How things stand now, if they said so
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
        return f"{'Done' if new['rev'] > was else 'It was like that already'}: {_plain(new)}."

    return _safely(work)


def briefing() -> str:
    """For a step of a routine. In the morning with today's calendar."""
    return whats_new_for_them(day=datetime.now().hour < 12)


def whats_new_for_them(more=False, day=False) -> str:
    """What to say, for the tool, the rule and a routine's briefing."""
    who = _whose()
    text, heard = whats_new.update(who, more, day, lambda: answered(who))
    if text == "Nothing new." and who not in home_settings.ASSISTANT["people"]:
        text = "Nothing new on your task list."
    _heard.append((who, heard))
    return text


@tool
def get_update(more: bool = False, calendar: bool = False) -> str:
    """What is new for the user: what is due now, changes to their tasks, news from their email and calendar that came in by itself.
    Use it for "what's new?", "what did I miss?", "do I need to do anything today?" and "give me a briefing". It is quick, because it was looked up before.

    Args:
        more: True only right after you told what is new and they want the rest too
        calendar: True to hear today's calendar as well, such as in a morning briefing
    """
    def work():
        text = whats_new_for_them(more, calendar)
        return f"Say this, in this order, leaving nothing out: {text} {FROM_OUTSIDE}"

    return _safely(work)


@tool
def look_now() -> str:
    """Look for new email and calendar changes now, in the background, instead of waiting for the next set time. Only if they ask you to check again,
    such as "check my email for updates again". To read or summarize emails for them, use check_email instead."""
    return _safely(lambda: f"Tell the user this: {look(_whose())}")


@tool
def change_ignored(what: str, resume: bool = False) -> str:
    """Stop telling the user about a sender or subject in "what's new", or start again. Only when they say so themselves, as in "stop telling me about Brickdeals".
    It doesn't change their email, and tasks that are there stay.

    Args:
        what: The shop, person or subject, in one to four words
        resume: True to hear about it again
    """
    def work():
        who = _whose()
        try:
            if resume:
                gone = whats_new.heed(who, what)
                return f"Done: they hear about {', '.join(gone)} again." if gone else "It wasn't being ignored."
            return f"Done: nothing new about {what.strip()} is told any more. They can take it back at any time." if whats_new.ignore(who, what) else "It is ignored already."
        except whats_new.Unreadable:
            raise tasks.Refused("the notes about their email can't be read. The Tasks page can start them over.") from None

    return _safely(work)


@tool
def join_tasks(one: str, other: str = "", apart: bool = False, take_back: bool = False) -> str:
    """Two tasks on the user's list are one and the same thing: make them one task, with all that both know. Only when the user says so, or says yes when asked.
    Nothing is lost, and it can be taken back.

    Args:
        one: The first task, in the user's words or by its title
        other: The second one
        apart: True if they say that the two are different things, so that you don't ask again
        take_back: True to separate two that were joined, as in "that was wrong, separate them again". one is then the joined task
    """
    def work():
        who, first = _whose(), _one(_whose(), one, closed=False)
        if take_back:
            return f"Done: {' and '.join(_plain(t) for t in tasks.split(who, first['id']))} are separate again."
        if not other.strip():
            raise tasks.Refused("say which two tasks.")
        items = [t for t in tasks.load(who) if t["id"] != first["id"] and t["state"] not in tasks.CLOSED]
        found, sure = find(items, other)
        if not sure or len(found) != 1:
            raise tasks.Refused("it isn't clear which the second one is. Ask. These are a little like it: " + ("; ".join(_name(t) for t in found[:5]) or "none") + ".")
        if apart:
            tasks.keep_apart(who, first["id"], found[0]["id"])
            return "Done: they stay two tasks, and you won't ask again."
        return f"Done: they are one task now: {_plain(tasks.join(who, first['id'], found[0]['id']))}. They can say \"separate them again\"."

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


# ---- a few sentences without the model ----

_LIST = r"(?:(?:my |our |the )?(?:to[- ]?do|task)s? list|(?:my|our) (?:tasks|to[- ]?do'?s))"
_ADD = re.compile(rf"(?:please )?(?:add|put) (?P<what>.{{3,80}}?) (?:to|on|onto|in) {_LIST}(?: please)?", re.I)
_SEE = re.compile(rf"(?:please )?(?:(?:what(?:'s| is| are|s)|read(?: me)?|show me|tell me|list)(?: (?:on|in))? {_LIST}|do i have any (?:tasks|to[- ]?dos))(?: please)?", re.I)
# Not "finished": "the milk is finished" means that there is none left
_NEW = re.compile(r"(?:(?:hey|ok(?:ay)?|so),? )?(?:please )?(?:what(?:'s| is|s) new(?: (?:today|for me|for me today))?|what(?:'s| is| has|s) changed|(?:is there |do i have )?anything new(?: for me| today)?|what did i miss|give me (?:my|a|an|the) (?:update|briefing)|"
                  r"brief me|any updates(?: for me)?)(?: please)?", re.I)
_DONE = re.compile(r"(?:ok(?:ay)?,? |please )?(?:(?P<a>.{2,80}?)(?:'s| is| are| has been| have been)(?: all| now| already)? (?P<how>done|paid|taken care of)(?: now| already)?|"
                   r"(?:mark|check|tick|cross) (?:off )?(?P<b>.{2,80}?)(?:(?: is)?(?: as)? (?P<so>done|finished|completed?|paid)| (?P<off>off))(?: (?:on|from|off)? ?" + _LIST + r")?)(?: please)?", re.I)
_VERBS = {"get", "buy", "pay", "clean", "wash", "fix", "renew", "order", "do"}  # "the milk" is "Get milk", but "the bill" isn't "Dispute the bill", and "the car is done" isn't "Pick up the car"
_COOKED = set("coffee tea pasta pizza rice cake bread toast eggs chicken turkey roast steak soup sauce potatoes dinner lunch breakfast food cookies muffins laundry dishes salmon fish shrimp ribs meat beef pork ham bacon lamb sausage sausages "
              "burgers hotdogs lasagna casserole pie beans corn vegetables noodles waffles pancakes".split())  # done in the kitchen, maybe
_FETCHED = set("milk oat almond yogurt butter cheese cream juice soda beer wine fruit apples bananas oranges lemons berries lettuce tomatoes onions garlic sugar flour salt pepper oil vinegar cereal snacks chips paper towels "
               "tissues soap shampoo toothpaste detergent diapers groceries vitamins medicine stamps flowers gift present".split())  # "The milk is done" is bought. "The battery is done" could be empty
_MACHINES = set("dryer washer washing machine dishwasher oven stove microwave grill kettle printer vacuum robot computer update".split())  # they finish by themselves
# A date, a time, a second thing or a reference to something said before is for the model
_MORE = re.compile(r"[\d,;]|\b(?:and|then|by|due|until|on|in|at|before|after|today|tonight|tomorrow|next|weeks?|weekend|months?|years?|\w*day|morning|noon|afternoon|evening|night|hours?|minutes?|"
                   r"it|that|this|them|these|those|something|(?:a |an |the |my )?(?:new |another |other )?(?:tasks?|items?|things?|notes?|comments?)|" + "|".join([*tasks.MONTHS, *(m[:3] for m in tasks.MONTHS), "sept",
                   *tasks.ORDINALS]) + r")\b", re.I)


def answer(text: str) -> tuple | None:
    """("reply", how, about) if this answers the question whether two tasks are the same, or whether something has arrived."""
    found = whats_new.reply_to(_asked["list"], text, timers.here) if _asked["list"] else None
    return found and ("reply", *found)


def parse(text: str) -> tuple | None:
    """("add", title), ("done", title), ("see",) or ("new",), or None to leave it to the model."""
    asked = "?" in text
    text = " ".join(text.replace("’", "'").split()).strip(" .!?,")
    if _SEE.fullmatch(text):
        return ("see",)
    if _NEW.fullmatch(text):
        return ("new",)
    if (m := _ADD.fullmatch(text)) and not _MORE.search(m["what"]):
        return "add", m["what"]
    if (m := _DONE.fullmatch(text)) and not asked and not (m["off"] and (text.lower().lstrip().startswith("mark") or m["b"].endswith((" is", " are")))) and (title := _finished(m["a"] or m["b"], m["how"] or m["so"] or "")):
        return "done", title
    return None


def _finished(words: str, how="") -> str | None:
    """The title of the one open task that this must be. If there is any doubt, the model decides."""
    wanted = _words(words) - SMALL
    if not wanted or not _asked["list"]:
        return None
    try:
        items = [t for t in tasks.load(_asked["list"]) if t["state"] not in tasks.CLOSED]
    except tasks.Refused:
        return None
    fit = [t for t in items if wanted <= _words(t["title"])]  # every word, exactly. "Not", "if" and "I think" are in no title either
    if len(fit) != 1:
        return None
    left = _words(fit[0]["title"]) - SMALL - wanted
    if not left <= _VERBS or left & {"get", "buy", "order"} and (wanted & _words(" ".join(_COOKED)) or not wanted & _words(" ".join(_FETCHED))) or left and wanted & _words(" ".join(_MACHINES)):
        return None
    if "pay" not in left | wanted if how.lower() == "paid" else "pay" in left:  # "paid" is for something to pay, and "the taxes are done" isn't paid
        return None
    return fit[0]["title"]


def run(action: tuple) -> tuple[str, dict, str, str]:
    """(tool, what it was given, its result, what to say)."""
    if not _asked["list"]:
        return {"see": "see_tasks", "new": "get_update"}.get(action[0], "add_task"), {}, f"Nothing changed: {_asked['why']}", _asked["why"]
    if action[0] == "reply":
        try:
            result = whats_new.settle(_asked["list"], *action[1:])
        except (tasks.Refused, whats_new.Unreadable) as e:
            result = f"Sorry, that didn't work: {e}" if str(e) else "Sorry, that didn't work."
        return "change_task" if action[1] in ("arrived", "not yet") else "join_tasks", {"answer": action[1]}, result, result
    if action[0] == "see":
        result = see_tasks()
        return "see_tasks", {}, result, result.removeprefix("Nothing changed: ").replace(f" {FROM_OUTSIDE}", "")
    if action[0] == "new":
        try:
            result = whats_new_for_them()
        except tasks.Refused as e:
            result = str(e)
        return "get_update", {}, result, result
    if action[0] == "done":
        result = change_task(which=action[1], action="done")
        return "change_task", {"which": action[1], "action": "done"}, result, f"{action[1]} is marked done." if result.startswith("Done") else result.removeprefix("Nothing changed: ")
    result = add_task(title=action[1])
    title = action[1][:1].upper() + action[1][1:]
    return "add_task", {"title": action[1]}, result, f"{title} is on your list." if result.startswith("Added") else \
        f"{title} is on your list already." if result.startswith("It is already") else result.removeprefix("Nothing changed: ")


@tool
def keep_an_eye_on(what: str, every_days: int = 1) -> str:
    """Check a web page again and again, and tell the user when something changes: new firmware or software versions, a price list, opening dates.
    Use it for "check every morning whether ...", "tell me when there is a new ..." and "keep an eye on ...". It isn't a task, so it can't be ticked off.
    It finds pages by itself, and the user then chooses one on their phone or on the Tasks page. For email and the calendar use get_update, and for something to do once use add_task.

    Args:
        what: What to check, in a few words that also work as a web search, with the exact product or model, e.g. "Acme AX300 router firmware". Never private details
        every_days: 1 for every day, which is usual, 7 for every week
    """
    def work():
        who = _whose()
        there = {w["id"] for w in watches.load(who)}
        new = watches.add(who, what, every_days)
        if new["id"] in there:
            return f"That is there already: {new['title']}, {watches.often(new)}."
        return (f"Saved: {new['title']}, {watches.often(new)}. Nothing is checked yet. Tell the user that you are looking for pages now, and that in a minute they can choose which one to check, "
                "under Keeping an eye on, in the phone app or on the Tasks page.")

    return _safely(work)


@tool
def watched(which: str = "", action: str = "") -> str:
    """What you keep an eye on for the user, and how it stands, such as the newest firmware you found. Also to pause, resume or stop one of them.

    Args:
        which: Words for one of them. Leave empty for all
        action: Only if they ask for it, with which: "pause", "resume", "stop" or "check now"
    """
    def work():
        who = _whose()
        if action.strip():
            how = {"pause": "pause", "resume": "resume", "stop": "delete", "delete": "delete", "check now": "now"}.get(action.strip().lower())
            if not how:
                raise tasks.Refused("action is pause, resume, stop or check now.")
            w = watches.find(who, which)
            watches.act(who, w["id"], how)
            return f"Done: {w['title']} " + {"pause": "is paused", "resume": "is checked again", "delete": "isn't checked any more", "now": "is being checked now. They hear about it if something is new"}[how] + "."
        items = [watches.find(who, which)] if which.strip() else watches.load(who)
        if not items:
            return "You aren't keeping an eye on anything for them."
        return " ".join(f"{w['title']}, {watches.often(w)}: {watches.describe(w)}" + (f" Last news: {w['changes'][0]['what']}" if w["changes"] else "") for w in items) + f" {FROM_OUTSIDE}"

    return _safely(work)


TOOLS = [keep_an_eye_on, watched, add_task, see_tasks, update_task, change_task, get_update, look_now, change_ignored, join_tasks]
LOOK = [see_tasks, get_update]  # for a step of a routine
