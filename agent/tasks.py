"""The task list: things to do, or that someone is waiting for. Each person has their own, and without voice profiles there is one for the home.

No model here. Every change goes through add(), change(), move() or restore(), under one lock, whether it comes from a voice or the page.
Saved in data/assistant/<person>/tasks.bin, encrypted for this Windows user. A task doesn't ring: that is what reminders are for.

    open      they need to do something
    waiting   somebody else does: a delivery, an answer
    later     hidden until look_again, and then it goes back to what it was before
    done      it worked out
    dropped   they don't want to hear about it any more

A task also knows how things stand, so that nobody has to find it out again:

    now       where it stands, in a sentence. A new one takes its place, and the old one stays in the history
    due       the next date, and in expected what should happen then, such as "delivery"
    history   what was done with the task, and what became known (fact), with when and from where
    finds     what was looked up or saved for it: options, links, prices. One can be chosen
    artifacts what is worth opening again: a report of a lookup, or a note of your own. Later also emails. An unknown kind still has a title
    numbers   order, booking or case numbers. Later they also tell which task an email belongs to
    done_when when it is finished, such as "it has arrived"

What a lookup found was written by strangers. Those parts say so (outside), and whoever reads them has to be careful: see guard.py.

rev goes up with every save. The page sends back the one it showed, so that it can't undo a newer change without noticing.
"""

import calendar
import copy
import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import timers
from windows_crypt import protect, unprotect

FOLDER = Path(__file__).resolve().parent / "data" / "assistant"
HOME = "_home"  # everybody's list, while nobody has a voice profile. No person's key can start with _
STATES, ACTIVE, CLOSED = ("open", "waiting", "later", "done", "dropped"), ("open", "waiting"), ("done", "dropped")
MOST_OPEN, TITLE, NOTE, STEPS = 300, 80, 400, 100
MOST_ARTIFACTS, TEXT, MOST_POINTS = 12, 1500, 8
MOST_FINDS, FIND, DETAIL, SHORT, MOST_NUMBERS = 20, 80, 200, 80, 10
NEW = {"expected": "", "done_when": "", "finds": [], "numbers": [], "artifacts": []}  # what tasks from before these were added don't have
FORGET_DAYS = 90  # closed tasks are deleted after this long
SAID = {"open": "Open again", "waiting": "Waiting for someone else", "done": "Done", "dropped": "Dropped"}
log = logging.getLogger("voice.tasks")
_lock = threading.RLock()


class Refused(Exception):
    """It can't be done. The text says why, for the user."""


class Changed(Refused):
    """Somebody else changed it first. now is how it is, or None if it is gone."""

    def __init__(self, now):
        super().__init__("This task was changed somewhere else in the meantime." if now else "This task isn't there any more.")
        self.now = now


class Unreadable(Refused):
    """The file is there but can't be read. It is never treated as empty, because the next save would then wipe it."""

    def __init__(self):
        super().__init__("The task list can't be read, so nothing is changed in it. The Tasks page can put back yesterday's copy.")


# ---- the files ----

def _file(who: str) -> Path:
    if not re.fullmatch(r"[\w-]{1,80}", who):
        raise Refused("There is no such list.")
    return FOLDER / who / "tasks.bin"


def _backup(who: str) -> Path:
    return _file(who).with_name("tasks-backup.bin")


def _again(work):
    """Another program, such as a virus scanner, can have the file open for a moment."""
    for wait in (.05, .1, .2, .4, None):
        try:
            return work()
        except PermissionError:
            if wait is None:
                raise Refused("The task list is in use by another program. Try again in a moment.") from None
            time.sleep(wait)


def _read(file: Path) -> list[dict]:
    if not file.exists():
        if file.name == "tasks.bin" and file.with_name("tasks-backup.bin").exists():  # it was there, so this isn't an empty list
            log.error("%s is gone", file)
            raise Unreadable
        return []
    try:
        found = json.loads(unprotect(_again(file.read_bytes)))
        if not isinstance(found, list) or not all(isinstance(t, dict) and t["state"] in STATES and t["id"] and t["title"] for t in found):
            raise ValueError("it isn't a list of tasks")
        return [{**copy.deepcopy(NEW), **t} for t in found]
    except (OSError, ValueError, KeyError) as e:
        log.error("%s can't be read: %s", file, type(e).__name__)
        raise Unreadable from None


def _swap(file: Path, content: bytes) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_suffix(".tmp")
    with temporary.open("wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())  # really on the disk, before it takes the place of the old one
    _again(lambda: temporary.replace(file))


def _save(who: str, items: list[dict]) -> None:
    file, backup = _file(who), _backup(who)
    try:
        if file.exists() and (not backup.exists() or date.fromtimestamp(backup.stat().st_mtime) < date.today()):
            _swap(backup, _again(file.read_bytes))  # as it was before the first change of the day. It was read just now, so it is good
        _swap(file, protect(json.dumps(items, ensure_ascii=False).encode("utf-8")))
    except OSError as e:
        log.error("the task list couldn't be saved: %s", type(e).__name__)
        raise Refused("The task list couldn't be saved.") from None


def _new_id() -> int:
    """One series for the whole home, and never the same one twice, also after a task is deleted."""
    counter = FOLDER / "next-id.txt"
    try:
        number = int(counter.read_text())
    except (OSError, ValueError):
        number = 1
    for file in FOLDER.glob("*/tasks*.bin"):  # the copies too
        try:
            number = max(number, *(t["id"] + 1 for t in _read(file)), 1)
        except Refused:
            pass
    try:
        _swap(counter, str(number + 1).encode())
    except OSError:
        raise Refused("The task list couldn't be saved.") from None
    return number


# ---- reading ----

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _note(task: dict, by: str, what: str, **more) -> None:
    """more: fact=True for something that became known, outside=True if a stranger wrote it."""
    history = [*task["history"], {"at": _now(), "by": by, "what": what, **more}]
    while len(history) > STEPS:  # facts are kept longest
        history.pop(next((i for i, e in enumerate(history) if not e.get("fact")), 0))
    task["history"] = history


def load(who: str, today: date | None = None) -> list[dict]:
    """The whole list, after what a new day changes: tasks come back from "later", and old closed ones are deleted."""
    today = today or date.today()
    with _lock:
        items, changed = _read(_file(who)), False
        # After a long time without a save, the clock may be wrong. Then nothing is deleted until the next save
        old = bool(items) and (today - date.fromtimestamp(_file(who).stat().st_mtime)).days < 60
        kept = [t for t in items if not (old and t["state"] in CLOSED and (t.get("closed") or "9")[:10] < str(today - timedelta(days=FORGET_DAYS)))]
        for t in kept:
            if t["state"] == "later" and (t.get("look_again") or "") <= str(today):
                t.update(state=t.get("before_later") or "open", before_later=None, look_again=None)
                t["news"] += 1
                t["rev"] += 1
                _note(t, "clock", "Back on its day")
                changed = True
        if changed or len(kept) < len(items):
            try:
                _save(who, kept)
            except Refused:
                pass  # it can still be looked at. The next time it is tried again
        return kept


def lists() -> list[str]:
    """Whose lists there are, by their keys."""
    return sorted({f.parent.name for f in FOLDER.glob("*/tasks*.bin")})


def backup_day(who: str) -> str | None:
    """The day of the copy that can be put back, if it is good."""
    try:
        return str(date.fromtimestamp(_backup(who).stat().st_mtime)) if _backup(who).exists() and _read(_backup(who)) is not None else None
    except Refused:
        return None


def in_order(items: list[dict]) -> list[dict]:
    """What is due first comes first, then the oldest."""
    return sorted(items, key=lambda t: (t.get("due") or "9999", t["id"]))


# ---- changing ----

def _text(value, most: int) -> str:
    if value is not None and not isinstance(value, str):
        raise Refused("That should be text.")
    value = " ".join((value or "").encode("utf-8", "ignore").decode().split())
    return value if len(value) <= most else value[:most - 1].rstrip() + "…"


def _title(value) -> str:
    value = _text(value, TITLE).strip(" .")
    if not value:
        raise Refused("A task needs a title.")
    return value[:1].upper() + value[1:]


def _day(value) -> str | None:
    if not value:
        return None
    try:
        return str(date.fromisoformat(str(value)))
    except ValueError:
        raise Refused("That isn't a date.") from None


def _until(value, today: date | None = None) -> str:
    day = _day(value)
    if not day or day <= str(today or date.today()):
        raise Refused("Later needs a day after today.")
    return day


def _numbers(value) -> list[str]:
    """Order numbers and the like, from "4471-B, 1002" or a list."""
    if value is not None and not isinstance(value, (str, list)):
        raise Refused("That should be text.")
    found = [_text(n, 40).strip(" .#") for n in (re.split(r"[,;\n]", value) if isinstance(value, str) else value or [])]
    if any(n and not re.search(r"\d", n) for n in found):
        raise Refused("A number needs at least one digit.")
    once = {}
    for n in found:
        once.setdefault(n.lower(), n)
    return [n for n in once.values() if n][-MOST_NUMBERS:]  # the newest, if there are too many


def _link(value) -> str:
    value = _text(value, 2000)
    if not value:
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme in ("http", "https") and parts.hostname and not parts.username and not re.search(r"[\s\\]", value):
            return value
    except ValueError:
        pass
    raise Refused("That isn't a web address. It should start with https://")


def add(who: str, title: str, note="", due=None, state="open", by="voice", until=None, expected="") -> dict:
    if state not in (*ACTIVE, "later"):
        raise Refused("A new task can be open, waiting or for later.")
    task = {"id": 0, "title": _title(title), "kind": "to do", "state": state, "before_later": "open" if state == "later" else None, "now": _text(note, NOTE),
            "due": _day(due), "look_again": _until(until) if state == "later" else None, "closed": None, "from": [{"type": by, "date": _now()[:10]}],
            "history": [{"at": _now(), "by": by, "what": "Added"}], "rev": 1, "news": 0, "told": None, **copy.deepcopy(NEW), "expected": _text(expected, SHORT)}
    if task["now"]:
        _note(task, by, task["now"], fact=True)
    with _lock:
        items = load(who)
        if sum(t["state"] not in CLOSED for t in items) >= MOST_OPEN:
            raise Refused(f"There are {MOST_OPEN} open tasks already. Close some first.")
        task["id"] = _new_id()
        _save(who, [*items, task])
    return task


def change(who: str, number: int, action: str, by="voice", rev: int | None = None, **given) -> dict:
    """action: done, dropped, open, waiting, later (until), edit (title, note, due, expected, done_when, numbers, state, until), delete,
    find (text, detail, link), choose (find: its id, or None), unfind (find),
    write (title, text, link, and artifact for a note that is there already) or remove (artifact). edit also takes choose and keep_note. Doing the same thing twice does no harm.
    rev: the one that the change is based on. None if it was looked up just now."""
    with _lock:
        items = load(who)
        task = next((t for t in items if t["id"] == number), None)
        if not task or rev is not None and rev != task["rev"]:
            raise Changed(task)
        if action == "delete":
            _save(who, [t for t in items if t is not task])
            return task
        if action in ("find", "choose", "unfind", "write", "remove"):
            if (_artifacts if action in ("write", "remove") else _finds)(task, action, by, given):
                task["rev"] += 1
                _save(who, items)
            return task
        what, fact, picked = [], "", False
        if action == "edit":
            new = {"title": _title(given["title"])} if "title" in given else {}
            new |= {"now": _text(given["note"], NOTE)} if "note" in given else {}
            new |= {"due": _day(given["due"])} if "due" in given else {}
            if "title" in new and new["title"] != task["title"]:
                what.append(f"Renamed, was “{task['title']}”")
            if "now" in new and new["now"] != task["now"]:
                fact = new["now"]
                if task["now"] and not any(e["what"] == task["now"] for e in task["history"]):  # written before the history kept these
                    _note(task, by, task["now"], fact=True)
                if not fact:
                    what.append("Note taken off")
            if "due" in new and new["due"] != task["due"]:
                what.append(f"Due {new['due']}" if new["due"] else "No date any more")
            new |= {"expected": _text(given["expected"], SHORT)} if "expected" in given else {}
            if "due" in new and not new["due"]:
                new["expected"] = ""  # it says what the date is for
            if new.get("expected", task["expected"]) != task["expected"] and new["expected"]:
                what.append(f"Expected: {new['expected']}")
            if "done_when" in given and (words := _text(given["done_when"], SHORT)) != task["done_when"]:
                new["done_when"] = words
                what.append(f"Finished when: {words}" if words else "No longer says when it is finished")
            if "numbers" in given and (found := _numbers(given["numbers"])) != task["numbers"]:
                new["numbers"] = found
                what.append(f"Number {', '.join(found)}" if found else "Numbers taken off")
            action = given.get("state") or task["state"]
            picked = "choose" in given and _finds(task, "choose", by, {"find": given["choose"]})
            picked = "keep_note" in given and _artifacts(task, "write", by, {"text": given["keep_note"]}) or picked
            if action == "later" == task["state"] and "until" not in given and new.get("due") and new["due"] != task["due"] and new["due"] < task["look_again"]:
                action = task["before_later"] or "open"  # it would be hidden on the day that counts
        else:
            new = {}
        if action not in STATES:
            raise Refused("A task can't be that.")
        if action == "later":
            until = given.get("until") or task["look_again"]
            until = until if until and until == task["look_again"] else _until(until)  # one that is there already may stay
            if task["state"] != "later" or until != task["look_again"]:
                what.append(f"Hidden until {until}")
                new |= {"look_again": until, "before_later": task["state"] if task["state"] in ACTIVE else task["before_later"] or "open"}
        elif action != task["state"]:
            what.append(SAID[action])
            new |= {"look_again": None, "before_later": None, "closed": _now() if action in CLOSED else None}
        if what or fact or picked or any(task[k] != v for k, v in new.items()):
            task.update(new, state=action, rev=task["rev"] + 1)
            if fact:
                _note(task, by, fact, fact=True)
            if what:
                _note(task, by, ". ".join(what))
            _save(who, items)
        return task


def _finds(task: dict, action: str, by: str, given: dict) -> bool:
    """Change what is saved with a task. Returns whether anything changed."""
    finds = task["finds"]
    if action == "find":
        what, link = _text(given.get("text"), FIND), _link(given.get("link"))
        if not what:
            raise Refused("Say what it is.")
        if any((f["what"].lower(), f["link"]) == (what.lower(), link) for f in finds):
            return False
        if len(finds) >= MOST_FINDS:
            raise Refused(f"{MOST_FINDS} things are saved with this task already. Take some off first.")
        finds.append({"id": max((f["id"] for f in finds), default=0) + 1, "what": what, "detail": _text(given.get("detail"), DETAIL), "link": link, "site": (urlsplit(link).hostname or "").removeprefix("www."),
                      "at": _now()[:10], "by": by, "outside": False, "chosen": False, "report": None})
        _note(task, by, f"Saved: {what}")
        return True
    wanted = next((f for f in finds if f["id"] == given.get("find")), None)
    if not wanted and (action == "unfind" or given.get("find") is not None):
        raise Refused("That isn't saved with the task any more.")
    if action == "unfind":
        finds.remove(wanted)
        _note(task, by, f"Taken off: {wanted['what']}", outside=wanted["outside"])
        return True
    if next((f for f in finds if f["chosen"]), None) is wanted:
        return False
    for f in finds:
        f["chosen"] = f is wanted
    _note(task, by, f"Chosen: {wanted['what']}" if wanted else "Nothing is chosen any more", fact=True, choice=True, outside=bool(wanted) and wanted["outside"])
    return True


def _artifacts(task: dict, action: str, by: str, given: dict) -> bool:
    """Write or remove one. Returns whether anything changed."""
    old = next((a for a in task["artifacts"] if a["id"] == given.get("artifact")), None)
    if not old and (action == "remove" or given.get("artifact") is not None):
        raise Refused("That isn't there any more.")
    if action == "remove":
        _drop(task, old)
        _note(task, by, f"{old['kind'].capitalize()} deleted: {old['title']}", outside=old["outside"])
        return True
    if old and old["kind"] != "note":
        raise Refused("Only your own notes can be changed.")
    text, link = _lines(given.get("text"), TEXT), _link(given.get("link"))
    title = _text(given.get("title"), TITLE) or _text(text.split("\n")[0], 60)
    if not title:
        raise Refused("Write something first.")
    new = {"title": title, "text": text, "link": link}
    if old:
        if all(old[k] == v for k, v in new.items()):
            return False
        old.update(new, at=_now())
        _note(task, by, f"Note changed: {title}")
        return True
    if any(a["kind"] == "note" and all(a[k] == v for k, v in new.items()) for a in task["artifacts"]):
        return False
    if not _place(task):
        raise Refused(f"{MOST_ARTIFACTS} notes are kept with this task already. Delete one first.")
    _add_artifact(task, {"kind": "note", "by": by, "outside": False, **new})
    _note(task, by, f"Note: {title}")
    return True


def _lines(value, most: int) -> str:
    """Like _text(), but the lines stay lines."""
    if not isinstance(value, str):
        return _text(value, most)
    return "\n".join(_text(line, most) for line in value.strip().splitlines())[:most].strip()


def _drop(task: dict, artifact: dict) -> None:
    task["artifacts"].remove(artifact)
    for f in task["finds"]:
        if f.get("report") == artifact["id"]:
            f["report"] = None


def _place(task: dict) -> bool:
    """Make room for one more: the oldest report goes, and never what someone wrote."""
    if len(task["artifacts"]) < MOST_ARTIFACTS:
        return True
    oldest = next((a for a in task["artifacts"] if a["kind"] == "report"), None)
    if oldest:
        _drop(task, oldest)
        _note(task, "clock", f"The oldest report made room: {oldest['title']}", outside=True)
    return bool(oldest)


def _add_artifact(task: dict, artifact: dict) -> int:
    task["last_artifact"] = max([task.get("last_artifact", 0), *(a["id"] for a in task["artifacts"])]) + 1  # never the number of one that was deleted
    task["artifacts"].append({"id": task["last_artifact"], "at": _now(), **artifact})
    return task["last_artifact"]


def _safe(link) -> str:
    try:
        return _link(link)
    except Refused:
        return ""


def keep(who: str, number: int, question: str, found: list[dict], report: dict | None = None, trouble="") -> tuple[int, bool]:
    """Save what a lookup found with its task, also if the list was given to somebody else meanwhile. found: the options, each with what, detail, link. report: title, answer, known, points (text, link), missing, links.
    It only adds, and can't change how the task stands. Returns how many options are new, and whether the report is kept."""
    with _lock:
        for who in [who, *(f.parent.name for f in FOLDER.glob("*/tasks.bin") if f.parent.name != who)]:  # an id is used only once in the home
            try:
                items = load(who)
            except Unreadable:
                continue
            if task := next((t for t in items if t["id"] == number), None):
                break
        else:
            raise Changed(None)
        number = None
        if report and _place(task):
            number = _add_artifact(task, {
                "kind": "report", "by": "lookup", "outside": True, "title": _text(report["title"], TITLE) or _text(question, TITLE), "question": _text(question, 300), "text": _text(report["answer"], TEXT),
                "known": bool(report["known"]), "points": [{"text": _text(p["text"], NOTE), "link": _safe(p["link"])} for p in report["points"]][:MOST_POINTS], "missing": _text(report["missing"], NOTE),
                "links": [link for link in map(_safe, report["links"]) if link][:MOST_POINTS]})
        there, new = {(f["what"].lower(), f["link"]) for f in task["finds"]}, []
        full, left = bool(report) and not number, 0
        for f in found:
            what, link = _text(f.get("what"), FIND), _safe(f.get("link"))
            if what and (what.lower(), link) not in there:
                if len(task["finds"]) + len(new) >= MOST_FINDS:  # the oldest that a lookup saved goes, but never the chosen one or their own
                    if not (oldest := next((x for x in task["finds"] if x["by"] == "lookup" and not x["chosen"]), None)):
                        full = True
                        break
                    task["finds"].remove(oldest)
                    left += 1
                there.add((what.lower(), link))
                new.append({"id": max((x["id"] for x in [*task["finds"], *new]), default=0) + 1, "what": what, "detail": _text(f.get("detail"), DETAIL), "link": link,
                            "site": (urlsplit(link).hostname or "").removeprefix("www."), "at": _now()[:10], "by": "lookup", "outside": True, "chosen": False, "report": number})
        task["finds"] += new
        task["rev"] += 1
        kept = " and ".join(w for w in ("a report" if number else "", f"{len(new)} {'option' if len(new) == 1 else 'options'}" if new else "") if w)
        _note(task, "lookup", f"Looked up: “{_text(question, 160)}”: {trouble or (kept + ' saved' if kept else 'there was no room to save it' if full else 'nothing new found')}"
              + (f". {left} older {'option' if left == 1 else 'options'} made room" if left else "") + (". There was no room for more" if full and kept else ""), fact=bool(kept))
        _save(who, items)
        return len(new), number is not None


def move(who: str, to: str) -> int:
    """Give all of one list to another, such as the shared one to the person who has a voice profile now."""
    with _lock:
        items, theirs = load(who), load(to)
        if who == to or not items:
            return 0
        there = {t["id"] for t in theirs}  # if it stopped half way the last time
        _save(to, [*theirs, *(t for t in items if t["id"] not in there)])  # first, so that nothing is lost if the power goes between the two
        _save(who, [])
        return len(items)


def restore(who: str) -> None:
    """Put back the copy of the last day that had a change. The file that can't be read is kept next to it."""
    with _lock:
        try:
            _read(_file(who))
        except Unreadable:
            good = _backup(who)
            if not good.exists():
                raise Refused("There is no older copy.") from None
            _read(good)
            try:
                if _file(who).exists():
                    _swap(_file(who).with_name(f"unreadable-{datetime.now():%Y%m%d-%H%M%S}.bin"), _again(_file(who).read_bytes))
                _swap(_file(who), _again(good.read_bytes))
            except OSError:
                raise Refused("The older copy couldn't be put back.") from None
            return
        raise Refused("The list can be read, so there is nothing to put back.")


# ---- the day someone means ----

NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())} | {"a": 1, "an": 1, "a couple of": 2}
MONTHS = "january february march april may june july august september october november december".split()
_MONTH = rf"(?P<month>{'|'.join(MONTHS)}|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?"
_NUMBER = rf"(?P<number>\d{{1,3}}|{'|'.join(sorted(NUMBERS, key=len, reverse=True))})"


ORDINALS = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth "
                                        "eighteenth nineteenth twentieth".split(), 1)} | {"thirtieth": 30}
ORDINALS |= {f"twenty{dash}{w}": 20 + i for w, i in list(ORDINALS.items())[:9] for dash in "- "} | {"thirty-first": 31, "thirty first": 31}
_ORDINAL = re.compile(rf"\b(?:{'|'.join(sorted(ORDINALS, key=len, reverse=True))})\b")


def day_of(text: str, today: date | None = None, end=False) -> date:
    """"Friday", "in two weeks", "the 15th", "January 4", "end of the month" or 2027-01-04. Raises ValueError if it isn't clear.
    end: something is due by then, so "next week" means its Friday and not its Monday."""
    today = today or date.today()
    text = re.sub(r"^(?:(?:by|on|due|until|till|before|the|at) )+", "", " ".join(text.lower().replace(",", " ").split()).strip(" ."))
    text = _ORDINAL.sub(lambda m: f"{ORDINALS[m[0]]}th", re.sub(r"^(?:sometime|some time|early|the) ", "", text))
    if not text:
        raise ValueError("no day")
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return date.fromisoformat(text)
    if m := re.fullmatch(rf"(?:in )?{_NUMBER} (?P<unit>day|week|month)s?(?: from (?:now|today))?", text):
        number = int(NUMBERS.get(m["number"], m["number"] if m["number"].isdigit() else 0))
        if m["unit"] == "month":
            years, month = divmod(today.month - 1 + number, 12)
            return date(today.year + years, month + 1, min(today.day, calendar.monthrange(today.year + years, month + 1)[1]))
        return today + timedelta(days=number * (7 if m["unit"] == "week" else 1))
    if m := re.fullmatch(rf"({'|'.join(timers.DAYS)}) (?:the )?(\S.*)", text):  # "Friday the 8th": both have to fit
        found = day_of(m[2], today, end)
        if found.weekday() != timers.DAYS.index(m[1]):
            raise ValueError("that date is another weekday")
        return found
    monday = today + timedelta(days=7 - today.weekday())
    if text == "next week":
        return monday + timedelta(days=4 if end else 0)
    if text in ("weekend", "this weekend"):
        return today if today.weekday() > 4 else today + timedelta(days=5 - today.weekday())
    if text in ("end of the week", "end of week", "this week"):
        return today + timedelta(days=(4 if today.weekday() < 5 else 6) - today.weekday())
    if text in ("end of the month", "end of month", "this month"):
        return today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if text == "next month":
        first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        return first.replace(day=calendar.monthrange(first.year, first.month)[1]) if end else first
    if m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)(?: (?:of|in) (?:the|(?P<this>this)|(?P<next>next)) month)?", text):  # the next day with that number
        first = (today.replace(day=1) + timedelta(days=32 if m["next"] else 0)).replace(day=1)
        for _ in range(12):
            if int(m[1]) <= calendar.monthrange(first.year, first.month)[1] and int(m[1]) and first.replace(day=int(m[1])) >= today:
                if m["this"] and first.month != today.month:
                    raise ValueError("that day has passed")
                return first.replace(day=int(m[1]))
            first = (first + timedelta(days=32)).replace(day=1)
        raise ValueError("no such day")
    ways = (rf"{_MONTH} (?:the )?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?: (?P<year>\d{{4}}))?", rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)? (?:of )?{_MONTH}(?: (?P<year>\d{{4}}))?")
    for way in ways:
        if m := re.fullmatch(way, text):
            month = next(i for i, name in enumerate(MONTHS, 1) if name.startswith(m["month"][:3]))
            if m["year"]:
                return date(int(m["year"]), month, int(m["day"]))
            for year in range(today.year, today.year + 5):  # up to a leap day
                if int(m["day"]) <= calendar.monthrange(year, month)[1] and (found := date(year, month, int(m["day"]))) >= today:
                    return found
            raise ValueError("no such day")
    found = timers.parse_day(text, today)
    return found + timedelta(days=7) if text.startswith("next ") and found == today else found


# ---- wording ----

def due_words(task: dict, today: date | None = None) -> str:
    if not task.get("due"):
        return ""
    today, day = today or date.today(), date.fromisoformat(task["due"])
    word = "expected" if task.get("expected") or task["state"] == "waiting" else "due"
    return " ".join(w for w in (task.get("expected"), "was" if day < today else "", word, "yesterday" if (today - day).days == 1 else timers.day_name(day, today)) if w)


def describe(task: dict, today: date | None = None) -> str:
    """One task in words, such as "Water bill, due Friday: 72 dollars"."""
    state = {"waiting": "waiting for someone else", "done": "done", "dropped": "dropped",
             "later": f"hidden until {timers.day_name(date.fromisoformat(task['look_again']), today)}" if task.get("look_again") else "for later"}.get(task["state"], "")
    parts = [task["title"], state, "" if task["state"] in CLOSED else due_words(task, today)]
    return ", ".join(p for p in parts if p) + (f": {task['now'].rstrip('.')}" if task["now"] else "")


def in_full(task: dict, today: date | None = None, options=False) -> tuple[str, bool]:
    """Everything a task knows, in plain sentences, and whether a stranger wrote some of it.
    Without options, what strangers wrote is only counted, so that the task can still be changed afterwards."""
    today, out, outside = today or date.today(), [describe(task, today)], False
    if task["state"] == "waiting" and task["due"] and task["due"] < str(today) and not any(e.get("fact") and not e.get("choice") and e["by"] != "lookup" and e["at"][:10] > task["due"] for e in task["history"]):
        out.append("That day has passed, and nothing newer is known")
    if task["done_when"] and task["state"] not in CLOSED:
        out.append(f"Finished when {task['done_when'].rstrip('.')}")
    if task["numbers"]:
        out.append(f"Number: {', '.join(task['numbers'])}")
    facts = [e for e in task["history"] if e.get("fact") and not e.get("choice")][-6:]  # what is chosen is told below
    if facts:
        outside |= any(e.get("outside") for e in facts)
        out.append("What became known: " + "; ".join(f"{timers.day_name(date.fromisoformat(e['at'][:10]), today)}: {e['what'].rstrip('.') if options or not e.get('outside') else 'they chose one of the saved options'}" for e in facts))
        outside = outside and options
    if task["finds"] and not options:
        chosen = next((i for i, f in enumerate(task["finds"], 1) if f["chosen"]), 0)
        out.append(f"{len(task['finds'])} {'option is' if len(task['finds']) == 1 else 'options are'} saved with it" + (f", and number {chosen} is chosen" if chosen else "") + " (options=True tells what they are)")
    elif task["finds"]:
        outside |= any(f["outside"] for f in task["finds"])
        out.append("Saved with it: " + "; ".join(f"{i}. {f['what']}" + (f", {f['detail'].rstrip('.')}" if f["detail"] else "") + (f", from {f['site']}" if f["site"] else "") + (" (chosen)" if f["chosen"] else "")
                                               for i, f in enumerate(task["finds"], 1)))
    if task["artifacts"]:
        out.append("Kept with it: " + "; ".join(f"{a['kind']} of {timers.day_name(date.fromisoformat(a['at'][:10]), today)}, " + (a["title"] if options or not a["outside"] else f"“{a['question']}”" if a.get("question") else "from outside")
                                              for a in task["artifacts"]) + " (report=... tells what one says)")
        outside |= options and any(a["outside"] for a in task["artifacts"])
    return ". ".join(out) + ".", outside


def in_report(artifact: dict, today: date | None = None) -> str:
    """All that one report or note says."""
    parts = [f"{artifact['kind'].capitalize()} of {timers.day_name(date.fromisoformat(artifact['at'][:10]), today or date.today())}: {artifact['title']}", artifact.get("text", ""),
             *(p["text"] + (f" ({(urlsplit(p['link']).hostname or '').removeprefix('www.')})" if p["link"] else "") for p in artifact.get("points", [])),
             "This isn't a full answer" if artifact["kind"] == "report" and not artifact.get("known") else "", f"Not found: {artifact['missing']}" if artifact.get("missing") else ""]
    return ". ".join(p.rstrip(". ") for p in parts if p) + "."
