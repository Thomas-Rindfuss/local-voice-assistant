"""What the looks in the background remember for each person, and what to say when they ask "what's new?".

No model here: code chooses what is said and in which order, from the task list (tasks.py) and this. So it is quick, and works without the model and the internet.
Saved in data/assistant/<person>/state.bin, encrypted like the tasks, next to them. Never a whole email, only who it was from, its subject and what it means.
"""

import contextlib
import copy
import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta

import home_settings
import tasks
import timers
from history import _words
from windows_crypt import protect, unprotect

MOST_SAID = 5  # things in one answer by voice
EMAIL = "email"  # the reason of a message about a new task, or about progress
KEEP_DAYS, KEEP_LOOKS, KEEP_MESSAGES = 7, 60, 100  # news, the log of looks, and what it would have sent
AGAIN_S = 600  # for "tell me the rest"
EMPTY = {
    "since": None,  # everything that arrived before this is handled. None: it has never looked
    "began": None,  # when it was switched on. What arrived before is a starting list, not news
    "handled": {},  # email id -> when it arrived, of those after "since"
    "failed": {},  # email id -> how often it couldn't be read
    "aside": [], "unread": [],  # emails that tried to give orders, and those that couldn't be read: id, sender, subject, date, told
    "cleared": [],  # emails that they took off that list
    "ignored": [], "news": [], "calendar": None, "looks": [], "messages": [], "searched": {},
    "trouble": None,  # {"what", "since"}
    "doubts": [], "doubted": None, "judged": [],  # tasks that may be one: id, one, other, asked (the days). When that was looked for last, and which pairs were compared, with their news then
    "arrivals": {},  # deliveries past their day that they were asked about: "task:due" -> the days
    "not_yet": {},  # and those that they said haven't come: "task:due" -> when they said so
    "last": None, "upkeep": None, "next": 1,
}
log = logging.getLogger("voice.looks")
_lock = threading.RLock()
ARRIVALS_A_DAY = 3
A_DAY, AGAIN_DAYS, ANSWER_S, CLEAR_S = 2, 3, 90, 900  # questions about the list: how many a day, when one comes back once, and how long a "yes" or "they are the same" is the answer to one
_asked_in = {}  # who saw the last question away from home, and in which of timers.AWAY: a bare "yes" at home isn't about it, and the other way round
_open = {}  # whose list -> (the doubt that they were just asked about, when)
_said = {}  # whose list -> (when, what was in the last answers)


class Unreadable(Exception):
    """The file is there but can't be read. It is never treated as empty, because then every email would be new again."""


def _file(who: str):
    return tasks._file(who).with_name("state.bin")


def load(who: str) -> dict:
    with _lock:
        file = _file(who)
        if not file.exists():
            return copy.deepcopy(EMPTY)
        try:
            found = json.loads(unprotect(tasks._again(file.read_bytes)))
            if not isinstance(found, dict):
                raise ValueError
            return {**copy.deepcopy(EMPTY), **found}
        except (OSError, ValueError, tasks.Refused) as e:
            log.error("%s can't be read: %s", file, type(e).__name__)
            raise Unreadable from None


@contextlib.contextmanager
def changing(who: str):
    """Read it, change it and save it, with nobody in between."""
    with _lock:
        state = load(who)
        yield state
        tasks._swap(_file(who), protect(json.dumps(state, ensure_ascii=False).encode("utf-8")))


def start_over(who: str) -> None:
    """After the file was damaged: the last two weeks are read again. Emails that are with a task already don't come twice."""
    with _lock:
        file = _file(who)
        if file.exists():
            tasks._again(lambda: file.replace(file.with_name(f"unreadable-state-{datetime.now():%Y%m%d-%H%M%S}.bin")))


def forget(who: str) -> None:
    """All that the looks know about this person, also the tasks and the copies."""
    with _lock, tasks._lock:
        for file in tasks._file(who).parent.glob("*.bin"):
            tasks._again(file.unlink)
        _said.pop(who, None)


def add_news(state: dict, text: str, sender="", kind="email", address="", today: date | None = None, again=False) -> int | None:
    """Returns its number. again: also if the same words are there already."""
    if again or not any(n["text"] == text for n in state["news"]):
        state["news"].append({"id": state["next"], "at": str(today or date.today()), "kind": kind, "text": text, "sender": sender, "address": address, "told": False})
        state["next"] += 1
        return state["next"] - 1


def heard(who: str, start: str) -> None:
    """News of this kind isn't new any more, because they have done something about it."""
    with contextlib.suppress(Unreadable), changing(who) as state:
        for n in state["news"]:
            if n["kind"] == "watch" and n["text"].startswith(start):
                n["told"] = True


def still_to_send(state: dict, m: dict, today: date) -> bool:
    """A message from today. What it keeps an eye on is also sent the next morning, if it was found at night. Not if they have heard it since."""
    if m.get("keep") and any(n["told"] and m["reason"] == f"news {n['id']}" for n in state["news"]):
        return False
    return not m.get("sent") and m["at"][:10] >= str(today - timedelta(days=1 if m.get("keep") else 0))


# ---- what they don't want to hear about ----

def ignores(state: dict, sender: str, address: str, subject: str) -> bool:
    there = _words(f"{sender} {address} {subject}")
    return any(i.get("address") and i["address"] == address or i.get("words") and _words(i["words"]) <= there for i in state["ignored"])


def ignore(who: str, words="", address="", by="voice") -> bool:
    words, address = tasks._text(words, 60).strip(" ."), address.strip().lower()[:200]
    if not address and not any(len(w) > 2 for w in _words(words)):
        raise tasks.Refused("say more exactly what to ignore, such as the name of a shop.")
    with changing(who) as state:
        if any((i.get("words", "").lower(), i.get("address")) == (words.lower(), address) for i in state["ignored"]):
            return False
        state["ignored"].append({"id": state["next"], "words": words if not address else "", "address": address, "name": words or address, "at": str(date.today()), "by": by})
        state["next"] += 1
        return True


def heed(who: str, words="", number: int | None = None) -> list[str]:
    """Take something off the ignore list. Returns what went."""
    with changing(who) as state:
        gone = [i for i in state["ignored"] if i["id"] == number or words and _words(words) & _words(i["name"])]
        state["ignored"] = [i for i in state["ignored"] if i not in gone]
        return [i["name"] for i in gone]


# ---- the calendar ----

def _when(start: str, today: date) -> str:
    day = timers.day_name(date.fromisoformat(start[:10]), today)
    return day if len(start) == 10 else f"{day} at {timers.clock(datetime.fromisoformat(start))}"


_MOMENT = re.compile(r"\{(\d{4}-\d\d-\d\d(?:T[^}]{5,20})?)\}")


def spoken(text: str, today: date) -> str:
    """Days are kept as they are, because "tomorrow" is wrong a day later."""
    return _MOMENT.sub(lambda m: _when(m[1], today), text)


def compare(old: dict | None, new: dict, look_up, today: date) -> list[str]:
    """What changed in the calendar since the last look, in sentences for spoken(). Only for the days that both looks covered.
    look_up: gives one event by its key, wherever it is now, or None if it is gone."""
    if not old:
        return []
    moment = lambda start: "{" + start + "}"
    last, out = str(date.fromisoformat(old["first"]) + timedelta(days=old["days"])), []
    for key, event in new["events"].items():
        was = old["events"].get(key)
        if event["mine"] or event["start"][:10] < str(today):
            continue
        if not was and event["start"][:10] < last:
            out.append(f"New in your calendar: {event['title']}, {moment(event['start'])}.")
        elif was and was["start"] != event["start"]:
            out.append(f"{event['title']} moved from {moment(was['start'])} to {moment(event['start'])}.")
        elif was and was["place"] != event["place"] and event["place"]:
            out.append(f"{event['title']}, {moment(event['start'])}, is now at {event['place']}.")
    for key, was in old["events"].items():
        if key in new["events"] or was["mine"] or was["start"][:10] < str(today):
            continue
        now = look_up(key)
        if not now:
            out.append(f"{was['title']}, {moment(was['start'])}, was cancelled.")
        elif now["start"] != was["start"]:
            out.append(f"{was['title']} moved from {moment(was['start'])} to {moment(now['start'])}.")
    return out[:8] + ([f"{len(out) - 8} more things changed in your calendar."] if len(out) > 8 else [])


def on_today(state: dict, today: date) -> list[str]:
    events = sorted((e["start"], e["title"]) for e in ((state["calendar"] or {}).get("events") or {}).values() if e["start"][:10] == str(today))
    return [f"{title} at {timers.clock(datetime.fromisoformat(start))}" if len(start) > 10 else title for start, title in events]


# ---- "what's new?" ----

_LONG_NUMBER = re.compile(r"(?<![\w$€£.,/-])(?=(?:[A-Z]*\d){5})[A-Z0-9]{8,40}(?![\w/-]|[.,]\d)", re.I)  # nobody can follow a tracking number that is read aloud. The task has it in full


def _end(text: str) -> str:
    return text if text.endswith((".", "?", "!", "…")) else text + "."


def _task_line(t: dict, today: date) -> str:
    """One task, to be said aloud."""
    due, now, title = t["due"] and date.fromisoformat(t["due"]), t["now"].rstrip("."), t["title"]
    if t["state"] in tasks.CLOSED:
        return _end(f"{title}: {t['question']}") if t["question"] else _end(f"{title} is done" + (f": {now}" if now else ""))
    more = f" {_end(now)}" if now else ""
    if t["question"]:
        return f"{title}:{more} {t['question']}"
    awaited = t["state"] == "waiting" or t["expected"]
    if due and due < today:
        day = "yesterday" if (today - due).days == 1 else f"on {timers.day_name(due, today)}"
        if t["state"] == "waiting" and tasks.heard_since(t, t["due"]):
            return f"{title} was expected {day}.{more}"
        return f"{title} was expected {day}, and I haven't seen anything about it." if t["state"] == "waiting" else f"{title} was {'planned' if awaited else 'due'} {day}.{more}"
    if due and (due - today).days < 2:
        return f"{'Expected' if awaited else 'Due'} {timers.day_name(due, today)}: {title}.{more}"
    first = t["told"] is None and any(e["what"] == "Added" and e["by"] == "email" for e in t["history"])
    if due and not re.search(rf"\b{due:%b}[a-z]*\.? {due.day}\b|\b{due.day}(st|nd|rd|th)?( of)? {due:%b}|\bthe {due.day}(st|nd|rd|th)\b|\b{due:%A}\b", now):  # a day, not the 10 in $72.10
        title += f", {tasks.due_words(t, today)}"
    if any(e["what"] == "Back on its day" and e["at"][:10] == str(today) for e in t["history"]):
        return f"Back on your list: {title}.{more}"
    return f"{'New on your list' if first else 'News about'}{':' if first else ''} {title}{'.' if first else ':'}{more}"


def update(who: str, more=False, day=False, replied=set, today: date | None = None) -> tuple[str, dict]:
    """What to say, and what counts as told once they have heard it. more: only what was left out just now. day: with today's calendar.
    replied: gives the email conversations that they answered lately. Only asked if it matters."""
    today, trouble = today or date.today(), ""
    tasks.ask_about(who, today)
    items = tasks.load(who, today)
    try:
        state = load(who)
    except Unreadable:
        state, trouble = copy.deepcopy(EMPTY), "I couldn't read my notes about your email, so I haven't looked. The Tasks page can start them over."
    at, before = _said.get(who, (0, set()))
    before = before if more and time.monotonic() - at < AGAIN_S else set()
    things, tomorrow, answers = [], str(today + timedelta(days=1)), None
    for t in tasks.in_order(items):
        news, active = tasks.is_news(t), t["state"] in tasks.ACTIVE
        emails = [f for f in t["from"] if f["type"] == "email"]
        if t["kind"] == "reply" and t["state"] == "open" and emails and (news or t["due"] and t["due"] <= tomorrow):
            answers = replied() if answers is None else answers
            if emails[-1].get("thread") in answers:
                continue  # the next look closes it
        if active and t["due"] and t["due"] <= tomorrow:
            things.append((1, ("task", t["id"], t["news"]), _task_line(t, today)))
        elif news and active and not (emails and ignores(state, emails[-1]["sender"], emails[-1]["address"], emails[-1]["subject"])):
            things.append((3 if t["question"] else 2, ("task", t["id"], t["news"]), _task_line(t, today)))
        elif news and t["state"] in tasks.CLOSED:
            things.append((3, ("task", t["id"], t["news"]), _task_line(t, today)))
    for n in state["news"]:
        if not n["told"] and (n.get("kind") == "watch" or not ignores(state, n["sender"], n["address"], n["text"])):
            things.append((4 if n["kind"] == "calendar" else 5, ("news", n["id"], 0), (f"{n['sender']}: " if n["sender"] else "") + _end(spoken(n["text"], today))))
    things = [x for x in sorted(things, key=lambda x: x[0]) if x[1][:2] not in before]
    shown, left = things[:MOST_SAID], things[MOST_SAID:]
    out, heard = [text for _, _, text in shown], {"tasks": {k[1]: k[2] for _, k, _ in shown if k[0] == "task"}, "news": [k[1] for _, k, _ in shown if k[0] == "news"], "notes": False}
    if left:
        out.append(f"There {'is one smaller thing' if len(left) == 1 else f'are {len(left)} smaller things'}. Do you want {'it' if len(left) == 1 else 'them'}?")
    if not more:
        if day and (events := on_today(state, today)):
            out.append(f"In your calendar today: {', '.join(events[:6])}{f', and {len(events) - 6} more' if len(events) > 6 else ''}.")
        if not things:
            out.insert(0, "Nothing new.")
        aside, unread = (sum(not x.get("told") for x in state[k]) for k in ("aside", "unread"))
        if aside:
            out.append(f"I set aside {'one email that tries' if aside == 1 else f'{aside} emails that try'} to give me orders. {'It is' if aside == 1 else 'They are'} on the Tasks page.")
        if unread:
            out.append(f"I couldn't read {'one email' if unread == 1 else f'{unread} emails'}. {'It is' if unread == 1 else 'They are'} on the Tasks page.")
        if trouble or state["trouble"]:
            out.append(trouble or in_words(state, today))
        heard["notes"] = bool(aside or unread)
    elif not things:
        out = ["That was all."]
    if not left and (doubt := next_doubt(state, items, today)):  # the last thing said, so that the answer can follow
        out.append(doubt["text"])
        heard["doubt"] = doubt["id"]
    elif not left and (late := next_arrival(state, [t for t in items if t["id"] in heard["tasks"]], today)):
        out.remove(_task_line(late, today))
        out.append(_arrived(late, today))
        heard["arrival"] = late["id"]
    _said[who] = (time.monotonic(), before | {k[:2] for _, k, _ in shown})
    return _LONG_NUMBER.sub(lambda m: f"ending in {m[0][-4:]}", " ".join(out)), heard


# ---- questions about the list ----

def next_doubt(state: dict, items: list[dict], today: date) -> dict | None:
    """The next pair of tasks to ask about, with the question. Each is asked once, and once more a few days later. After that it is only on the page."""
    going = {t["id"]: t for t in items if t["state"] not in tasks.CLOSED}
    if sum(str(today) in d["asked"] for d in state["doubts"]) >= A_DAY:
        return None
    for d in state["doubts"]:
        one, other = going.get(d["one"]), going.get(d["other"])
        if not one or not other or other["id"] in one["apart"] or len(d["asked"]) > 1 or d["asked"] and d["asked"][-1] > str(today - timedelta(days=AGAIN_DAYS)):
            continue
        return {**d, "text": f"One question: on your list are {_called(one, other)}, and {_called(other, one)}. Are they the same thing?"}
    return None


def next_arrival(state: dict, items: list[dict], today: date) -> dict | None:
    """The next delivery whose day has passed without a notice. Some shops and carriers never send one, so only they know. Asked once, and once more a few days later. A "no" starts that again."""
    if sum(str(today) in days for days in state["arrivals"].values()) >= ARRIVALS_A_DAY:
        return None
    for t in items:
        asked = state["arrivals"].get(f"{t['id']}:{t['due']}", [])
        if t["kind"] == "delivery" and t["state"] == "waiting" and not t["question"] and t["due"] and t["due"] < str(today) and len(asked) < 2 and not (asked and asked[-1] > str(today - timedelta(days=AGAIN_DAYS))):
            return t
    return None


def _arrived(t: dict, today: date) -> str:
    due, known = date.fromisoformat(t["due"]), f" {_end(t['now'])}" if t["now"] and tasks.heard_since(t, t["due"]) else ""
    return f"{t['title']} was expected {'yesterday' if (today - due).days == 1 else f'on {timers.day_name(due, today)}'}.{known} Has it arrived?"


arrival_question = _arrived


def questions(who: str, today: date | None = None) -> list[dict]:
    """Everything that only they can answer, for a page: {"text"} with "id" for two tasks that may be one, or with "arrival" and "due" for a delivery.
    Each stays until it is answered, however often it was asked aloud. After "not yet" a delivery is left alone for a few days."""
    today = today or date.today()
    state, items = load(who), tasks.in_order(tasks.load(who, today))
    going = {t["id"]: t for t in items if t["state"] not in tasks.CLOSED}
    found = [{"id": d["id"], "text": f"{_called(going[d['one']], going[d['other']])}, and {_called(going[d['other']], going[d['one']])}: are they the same thing?"}
             for d in state["doubts"] if d["one"] in going and d["other"] in going and d["other"] not in going[d["one"]]["apart"]]
    for t in items:
        if t["kind"] == "delivery" and t["state"] == "waiting" and not t["question"] and t["due"] and t["due"] < str(today) \
                and state["not_yet"].get(f"{t['id']}:{t['due']}", "") <= str(today - timedelta(days=AGAIN_DAYS)):
            found.append({"arrival": t["id"], "due": t["due"], "text": _arrived(t, today)})
    return found


def asked_at(who: str) -> str | None:
    """Where away from home they saw the last question, if it was there."""
    return _asked_in.get(who)


def close(who: str) -> None:
    """The last question isn't open any more."""
    _open.pop(who, None)


def open_question(who: str) -> dict | None:
    """What they were asked last and haven't answered, for the buttons in Telegram: {"arrival", "due"}, or a doubt with its "id"."""
    asked, at = _open.get(who, (None, 0))
    return asked if isinstance(asked, dict) and time.monotonic() - at < ANSWER_S else None


def _asked_now(who: str, state: dict, task: dict) -> None:
    """They hear the question about this delivery. What is about tasks that are gone is dropped."""
    key, there = f"{task['id']}:{task['due']}", {f"{t['id']}:{t['due']}" for t in tasks.load(who)}
    state["arrivals"] = {k: days for k, days in state["arrivals"].items() if k in there}
    state["arrivals"][key] = [*state["arrivals"].get(key, []), str(date.today())]
    _open[who] = ({"arrival": task["id"], "due": task["due"]}, time.monotonic())


def _called(task: dict, beside: dict) -> str:
    """Its title, and more if the other one is called the same."""
    if task["title"].lower() != beside["title"].lower():
        return task["title"]
    sender = next((f["sender"] for f in task["from"] if f.get("sender")), "")
    return ", ".join(p for p in (task["title"], f"from {sender}" if sender else "", tasks.due_words(task)) if p)


SAME = re.compile(r"(?:(?:yes|yeah|yep|yup|correct|right),? )?(?:(?:they|those|these|both)(?:'re| are)? |(?:it|that)(?:'s| is) )?(?:all |both |one and )?(?:the )?same(?: (?:thing|task|item|one|order|purchase))?"
                  r"|(?:(?:yes|yeah|yep),? )?(?:please )?(?:merge|join|combine) (?:them|those|these|the two|both)(?: together)?|(?:(?:yes|yeah|yep),? )?put (?:them|those) together", re.I)
APART = re.compile(r"(?:(?:no|nope),? )?(?:(?:they|those|these)(?:'re| are)? |(?:it|that)(?:'s| is) )?(?:two )?(?:separate|different|not the same)(?: (?:things|tasks|items|orders|ones?|thing))?"
                   r"|(?:(?:no|nope),? )?keep (?:them|those|both) (?:separate|apart)|(?:no,? )?(?:they|those|these) (?:aren't|are not) the same(?: thing)?", re.I)
YES, NO = re.compile(r"yes|yeah|yep|yup|yes please|yes they are|they are|correct|that's right|right", re.I), re.compile(r"no|nope|no they(?:'re not| aren't| are not)|they(?:'re not| aren't| are not)|not really", re.I)
HERE = re.compile(r"(?:(?:yes|yeah|yep|yup),? )?(?:(?:it|they|that|those)(?:'s| has| have|'ve| is| are|'re)? (?:already )?(?:arrived|here|came|delivered|been delivered|did|has|have)|it was delivered|i (?:already )?(?:(?:have |'ve )?(?:got|received)|have) (?:it|them)|got (?:it|them)|arrived)(?: already| yesterday| today| last week)?", re.I)
NOT_HERE = re.compile(r"(?:(?:no|nope),? )?(?:not yet|(?:it|they|that) (?:hasn't|haven't|has not|have not|didn't|did not|isn't|is not|aren't)(?: (?:arrived|come|here|been delivered))?(?: yet)?|(?:i'm |we're )?still waiting(?: for (?:it|them))?|i (?:haven't|have not|didn't) (?:got|gotten|get|received|receive) (?:it|them)(?: yet)?)", re.I)
CAME = re.compile(r"(?:yes|yeah|yep|yup) (?P<what>(?:(?!not\b|no\b|but\b|if\b|except\b|only\b|one of|some|half|part)[\w'-]+ ){1,8}?)(?:has |have |'ve |just |already )*(?:arrived|came|come|been delivered|(?:was|were) delivered|is here|are here)", re.I)  # "yes, the lamp has arrived"
BACK = re.compile(r"(?:no,? |please )?(?:separate|split|unmerge) (?:them|those|these|it|the two)(?: again| up)?(?: please)?", re.I)


def reply_to(who: str, text: str, place="") -> tuple | None:
    """("same" or "apart", the doubt), or ("arrived" or "not yet", which delivery), if this answers the question that they just heard, or ("back", task) to take the last join back. A bare yes or no only counts right after the question."""
    plain = " ".join(text.replace("’", "'").replace(",", " ").split()).strip(" .!?")
    doubt, at = _open.get(who, (None, 0))
    ago = time.monotonic() - at
    if not doubt or ago > CLEAR_S:
        return None
    if (place if place in timers.AWAY else None) != _asked_in.get(who):
        ago = max(ago, ANSWER_S)  # only a clear answer, such as "it has arrived"
    if isinstance(doubt, int):  # already joined: that is the task
        return ("back", doubt) if BACK.fullmatch(plain) else None
    if "arrival" in doubt:
        plain = " ".join(re.sub(r"\b(?:uh|um|er|well)\b", " ", plain, flags=re.I).split())
        came = CAME.fullmatch(plain) if ago < ANSWER_S else None
        if came and _names_another(who, came["what"], doubt["arrival"]):
            return None
        if came or HERE.fullmatch(plain) or ago < ANSWER_S and YES.fullmatch(plain):
            return "arrived", doubt
        if NOT_HERE.fullmatch(plain) or ago < ANSWER_S and NO.fullmatch(plain):
            return "not yet", doubt
    elif SAME.fullmatch(plain) or ago < ANSWER_S and YES.fullmatch(plain):
        return "same", doubt
    elif APART.fullmatch(plain) or ago < ANSWER_S and NO.fullmatch(plain):
        return "apart", doubt
    if ago < ANSWER_S and not doubt.get("late"):
        doubt["late"] = True
        _open[who] = (doubt, time.monotonic() - ANSWER_S)  # they went on with something else, so a later yes is about that
    return None


def _names_another(who: str, words: str, number: int) -> bool:
    """Whether they answered about something else on their list."""
    said = set(re.findall(r"[a-z]{3,}", words.lower())) - {"the", "and", "has", "have", "order", "delivery", "package", "shipment"}
    titles = {t["id"]: set(re.findall(r"[a-z]{3,}", t["title"].lower())) for t in tasks.load(who) if t["state"] not in tasks.CLOSED}
    return not said & titles.get(number, set()) and any(said & title for title in titles.values())


def settle(who: str, how: str, about, by="voice", follow=True) -> str:
    """Do what they said about the two tasks, or about the delivery. Returns what to say. follow: go on with the next delivery."""
    if how in ("arrived", "not yet"):
        return _delivered(who, how == "arrived", about, by, follow)
    if how == "back":
        first, second = tasks.split(who, about, by)
        _open.pop(who, None)
        return f"Okay, {first['title']} and {second['title']} are separate again."
    items = {t["id"]: t for t in tasks.load(who)}
    one, other = items.get(about["one"]), items.get(about["other"])
    _open.pop(who, None)
    with changing(who) as state:
        state["doubts"] = [d for d in state["doubts"] if d["id"] != about["id"]]
    if not one or not other or {one["state"], other["state"]} & set(tasks.CLOSED):
        return "One of them isn't on your list any more, so there is nothing to change."
    if how == "apart":
        tasks.keep_apart(who, one["id"], other["id"])
        return "Okay, I keep them separate."
    task = tasks.join(who, one["id"], other["id"], by)
    _open[who] = (task["id"], time.monotonic())
    return f"Okay, they are one task now: {task['title']}. If that was wrong, say: separate them again."


def _delivered(who: str, here: bool, about: dict, by: str, follow=True) -> str:
    _open.pop(who, None)
    items = {t["id"]: t for t in tasks.load(who)}
    task = items.get(about["arrival"])
    if not task or task["state"] in tasks.CLOSED:
        return "That isn't on your list any more, so there is nothing to change."
    if here:
        tasks.change(who, task["id"], "done", by)
        said = f"Okay, {task['title']} is done."
    else:
        said = f"Okay, {task['title']} stays on your list. I'll ask again in a few days."
    with changing(who) as state:
        if not here:
            state["arrivals"][f"{task['id']}:{task['due']}"] = [str(date.today())]
            there = {f"{t['id']}:{t['due']}" for t in items.values()}
            state["not_yet"] = {k: day for k, day in state["not_yet"].items() if k in there} | {f"{task['id']}:{task['due']}": str(date.today())}
        if follow and (late := next_arrival(state, tasks.in_order(tasks.load(who)), date.today())):
            _asked_now(who, state, late)
            said += f" And {_arrived(late, date.today())}"
    return said


def in_words(state: dict, today: date | None = None) -> str:
    """What is wrong with the looks."""
    since = datetime.fromisoformat(state["trouble"]["since"])
    away = ((today or date.today()) - since.date()).days
    when = ("yesterday" if away == 1 else "today" if away < 1 else timers.day_name(since.date(), today)) + f" at {timers.clock(since)}"
    return f"I haven't been able to check your email since {when}. {state['trouble']['what']}"


def told(who: str, heard: dict, where: str) -> None:
    """They heard it to the end, or it was shown in full."""
    if heard.get("doubt") or heard.get("arrival"):
        _asked_in.pop(who, None)
        if where in timers.AWAY:
            _asked_in[who] = where
    if heard["tasks"]:
        tasks.told(who, heard["tasks"], where)
    if heard.get("doubt"):
        with contextlib.suppress(Unreadable), changing(who) as state:
            for d in state["doubts"]:
                if d["id"] == heard["doubt"]:
                    d["asked"].append(str(date.today()))
                    _open[who] = (dict(d), time.monotonic())
    if heard.get("arrival") and (late := next((t for t in tasks.load(who) if t["id"] == heard["arrival"] and t["due"]), None)):
        with contextlib.suppress(Unreadable), changing(who) as state:
            _asked_now(who, state, late)
    if heard["news"] or heard["notes"]:
        with contextlib.suppress(Unreadable), changing(who) as state:
            for n in state["news"]:
                n["told"] = n["told"] or n["id"] in heard["news"]
            for x in [*state["aside"], *state["unread"]] if heard["notes"] else ():
                x["told"] = True


# ---- after a look ----

def tidy(state: dict, today: date) -> None:
    """Delete what is past its time."""
    old = str(today - timedelta(days=KEEP_DAYS))
    state["news"] = [n for n in state["news"] if n["at"] >= old]
    state["looks"], state["messages"] = state["looks"][-KEEP_LOOKS:], state["messages"][-KEEP_MESSAGES:]
    month = str(today - timedelta(days=30))
    for k in ("aside", "unread"):
        state[k] = [x for x in state[k] if x["date"] >= month][-50:]


def from_email(t: dict) -> dict | None:
    """The step in its history, if the news about a task is from an email. Not if they have closed it themselves since."""
    step = next((e for e in reversed(t["history"]) if e.get("email")), None)
    return step if step and tasks.is_news(t) and (t["state"] in tasks.ACTIVE or t["state"] == "done" and t["history"][-1]["by"] == "email") else None


def would_message(who: str, state: dict, now: datetime | None = None) -> list[dict]:
    """What is worth a message. The phone app or Telegram sends it, and the page shows it. Each is there once."""
    now = now or datetime.now()
    first, last = home_settings.ASSISTANT["message_window"]
    if not first <= f"{now:%H:%M}" <= last:
        return []  # a later look finds it again, if it still counts
    today, tomorrow, there, new = str(now.date()), str(now.date() + timedelta(days=1)), {(m["task"], m["reason"], m["news"]) for m in state["messages"]}, []
    lately = (now - timedelta(days=1)).isoformat(timespec="seconds")
    for t in tasks.load(who, now.date()):
        step = from_email(t)
        if step and (step["at"] < lately or any(ignores(state, f["sender"], f["address"], f["subject"]) for f in [f for f in t["from"] if f["type"] == "email"][-1:])):
            step = None
        if t["state"] not in tasks.ACTIVE and not step:
            continue
        back = any(e["what"] == "Back on its day" and e["at"][:10] == today for e in t["history"])
        reason = "back" if back else f"due {t['due']}" if t["due"] in (today, tomorrow) and t["state"] in tasks.ACTIVE else ""
        if step and not reason and not any(k[0] == t["id"] and k[2] >= t["news"] for k in there):  # new, or there is progress
            reason = EMAIL
        if reason and not any(k[:2] == (t["id"], reason) and k[2] >= t["news"] for k in there):
            new.append({"at": now.isoformat(timespec="seconds"), "task": t["id"], "rev": t["rev"], "news": t["news"], "reason": reason, "text": _task_line(t, now.date()), "buttons": ["done", "later", "drop"]})
    for n in state["news"]:
        text = spoken(n["text"], now.date())
        if n["kind"] == "calendar" and re.search(r"\b(moved|cancelled)\b", text) and re.search(r"\b(today|tomorrow)\b", text) and n["at"] == today and (None, f"news {n['id']}", 0) not in there:
            new.append({"at": now.isoformat(timespec="seconds"), "task": None, "rev": 0, "news": 0, "reason": f"news {n['id']}", "text": text, "buttons": []})
    state["messages"] += new
    return new
