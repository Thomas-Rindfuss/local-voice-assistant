"""What the assistant keeps an eye on: web pages that it reads again every day, such as a list of firmware versions.

It reads only pages that the person chose, and code compares them with last time. For versions no model is needed. On other pages the
model says whether the new lines matter for what they asked (voice/watching.py). Nothing is said until something changes, or until a page
couldn't be read for three days: silence must not look like "nothing new". It never downloads or installs anything.
"""

import contextlib
import copy
import hashlib
import json
import logging
import re
import time
from datetime import date, datetime, timedelta

import tasks
import timers
import web_pages
import whats_new
from windows_crypt import protect, unprotect

MOST, MOST_PAGES, KEEP = 20, 3, 20  # things, pages for one, and changes that are shown
TRIED_S, SILENT_DAYS = 2 * 3600, 3  # when a page that failed is tried again, and when they hear about it
NEW = {"state": "choose", "every": 1, "pages": [], "candidates": None, "note": "", "failed": None, "trouble": "", "said": False, "tried": 0, "asked": False, "checked": None, "changes": []}
ABOUT_VERSIONS = re.compile(r"\b(firmware|versions?|releases?|drivers?|bios|software|updates?|changelog)\b", re.I)
VERSION = re.compile(r"(?<![A-Za-z0-9.$€£])(?<![$€£]\s)(?<!\d,)v?(\d{1,4}(?:\.\d{1,5}){1,4})(?:[-_. ]?(release|rc|beta|alpha|snapshot|build)(?![a-z:])(?:[-_. ]?(\d{1,6})(?!\.?\d|/\d|(?<=\d{4})-\d|-\d{1,2}-\d{4}|\s(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)))?)?"
                     r"(?!\.?\d|[A-Za-z]|\s?(?:[KMGT]i?B|[GM]Hz|mm|cm|inch|stars?|USD|EUR|GBP|dollars?|euros?)\b|\s?[%€£])", re.I)
HOME = re.compile(r"(10|127)(\.\d{1,3}){3}$|(192\.168|172\.(1[6-9]|2\d|3[01]))(\.\d{1,3}){2}$")  # addresses in a home network
PRICE = re.compile(r"[$€£]\s?\d|\d\s?([€£]|(USD|EUR|GBP|dollars?|euros?)\b)", re.I)
GENERAL = {"firmware", "version", "release", "driver", "bio", "bios", "software", "update", "changelog", "new", "check", "price", "page", "thing", "one", "the", "my", "for", "of", "on", "a", "an", "about", "watch", "latest", "newest"}
EARLY = re.compile(r"(?<![a-z])(snapshots?|beta|alpha|rc\d*|testing|nightly|preview|pre-?releases?)(?![a-z])", re.I)
STABLE = re.compile(r"(?<![a-z])(stable|release\d*)(?![a-z])", re.I)
NAMED = re.compile(r"(version|firmware|release|driver|\bv|_v)[\s:]*$", re.I)
KINDS = {"stable": ", a stable release", "pre-release": ", a pre-release", "": ". The page doesn't say whether it is stable"}
RANK = {"alpha": 0, "beta": 1, "snapshot": 1, "rc": 2, "": 3, "release": 4, "build": 4}
log = logging.getLogger("voice.watches")


def _file(who: str):
    return tasks._file(who).with_name("watches.bin")


def load(who: str) -> list[dict]:
    with tasks._lock:
        file = _file(who)
        if not file.exists():
            return []
        try:
            return [{**copy.deepcopy(NEW), **w} for w in json.loads(unprotect(tasks._again(file.read_bytes)))]
        except (OSError, ValueError, TypeError) as e:
            log.error("%s can't be read: %s", file, type(e).__name__)
            raise tasks.Refused("What I keep an eye on can't be read, so nothing is changed in it.") from None


@contextlib.contextmanager
def changing(who: str):
    with tasks._lock:
        items = load(who)
        yield items
        try:
            tasks._swap(_file(who), protect(json.dumps(items, ensure_ascii=False).encode("utf-8")))
        except OSError:
            raise tasks.Refused("It couldn't be saved.") from None


def start_over(who: str) -> None:
    """After the file was damaged. It is put aside, and what was in it has to be set up again."""
    with tasks._lock:
        try:
            load(who)
        except tasks.Refused:
            file = _file(who)
            tasks._again(lambda: file.replace(file.with_name(f"unreadable-watches-{datetime.now():%Y%m%d-%H%M%S}.bin")))


def people() -> list[str]:
    return sorted(f.parent.name for f in tasks.FOLDER.glob("*/watches.bin"))


def _one(items: list[dict], number: int) -> dict:
    found = next((w for w in items if w["id"] == number), None)
    if not found:
        raise tasks.Refused("This isn't there any more.")
    return found


def page(url: str) -> dict:
    try:
        url = web_pages.clean(url if "://" in url else f"https://{url}")
    except web_pages.CantOpen as e:
        raise tasks.Refused(f"That page can't be used: {e}.") from None
    if not re.search(r"[a-z]", host := url.split("/")[2]) or "." not in host or ":" in host:  # reading it would be refused too, but later
        raise tasks.Refused("That isn't the address of a public web page.")
    return {"url": url, "site": web_pages.site(url), "seen": None, "odd": [], "versions": None, "top": None}


def add(who: str, title: str, every: int = 1, by="voice", pages=(), note="") -> dict:
    title = tasks._title(title)
    with changing(who) as items:
        if same := next((w for w in items if w["title"].lower() == title.lower()), None):
            return same
        if len(items) >= MOST:
            raise tasks.Refused(f"I can keep an eye on {MOST} things at most. Stop one of them first.")
        new = {**copy.deepcopy(NEW), "id": max([int(time.time()), *(w["id"] + 1 for w in items)]), "title": title, "every": min(max(int(every), 1), 30),
               "since": str(date.today()), "by": by, "note": note, "pages": [page(u) for u in pages][:MOST_PAGES]}
        if new["pages"]:
            new.update(state="on", candidates=[], asked=True)
        items.append(new)
        return new


def act(who: str, number: int, action: str, url="") -> dict:
    """What the buttons and the voice can do. Only "page" makes it read an address, so that is always the person's own choice."""
    w = _act(who, number, action, url)
    if action in ("page", "delete"):
        whats_new.heard(who, f"{w['title']}: ")  # what it said about it until now
    return w


def _act(who: str, number: int, action: str, url: str) -> dict:
    with changing(who) as items:
        w = _one(items, number)
        if action == "page":
            new = page(str(url)[:1000])
            if any(p["url"] == new["url"] for p in w["pages"]):
                return w
            if len(w["pages"]) >= MOST_PAGES:
                raise tasks.Refused(f"It can read {MOST_PAGES} pages for one thing. Take one off first.")
            w["pages"].append(new)
            w.update(state="on", checked=None, tried=0, asked=True, candidates=[c for c in w["candidates"] or [] if c["url"] != new["url"]])
        elif action == "unpage" and len(w["pages"]) > 1:
            w["pages"] = [p for p in w["pages"] if p["url"] != url]
        elif action == "pause" and w["state"] == "on":
            w["state"] = "paused"
        elif action == "resume" and w["state"] == "paused":
            w.update(state="on", checked=None, tried=0, asked=True, failed=None, trouble="", said=False)
        elif action == "now" and w["state"] == "on":
            w.update(checked=None, tried=0, asked=True)
        elif action == "find" and w["state"] == "choose":
            w.update(candidates=None, trouble="")
        elif action == "delete":
            items.remove(w)
        else:
            raise tasks.Refused("That isn't possible now.")
        return w


# ---- versions ----

def _before(line: str, at: int) -> str:
    """What stands right before it. Not the whole line: a feed can be one line of a megabyte."""
    return line[max(0, at - 60):at]


def _dated(numbers: str) -> bool:
    """Whether it has the shape of a date. Some versions have it too, such as 2026.11.2."""
    parts = numbers.split(".")
    if len(parts) != 3:
        return False
    a, b, c = (int(n) for n in parts)
    return 1990 <= a <= 2100 and 1 <= b <= 12 and 1 <= c <= 31 or 1 <= a <= 31 and 1 <= b <= 31 and 1990 <= c <= 2100 or \
        all(len(n) == 2 for n in parts) and 1 <= b <= 12 and (1 <= a <= 31 and 20 <= c <= 39 or 20 <= a <= 39 and 1 <= c <= 31)


def _kind(m, line: str, alone: bool, url: str) -> str:
    """"stable", "pre-release", or "" if the page doesn't say. First the words next to it count."""
    if m[2] and m[2].lower() in ("rc", "beta", "alpha", "snapshot"):
        return "pre-release"
    near = [(re.findall(r"([\w-]+)[\s:(]{0,3}$", _before(line, m.start())) or [""])[0], (re.findall(r"^[\s(,]{0,2}([\w-]+)", line[m.end():m.end() + 60]) or [""])[0], line if alone and len(line) < 200 and len(line.split()) < 7 else ""]  # a long line is about more than that
    for words in [*near, url.split("/", 3)[-1]]:
        if EARLY.search(words):
            return "pre-release"
        if STABLE.search(words):
            return "stable"
    return ""


def versions(text: str, url: str, known=()) -> list[dict]:
    """All versions on a page: key to compare them by, name, kind, and whether it is one for sure. known: those from last time."""
    there = []
    for line in text.split("\n"):
        home = re.search(r"\b(ip|address|dns|gateway)\b", line, re.I)
        here = [(m, bool(NAMED.search(_before(line, m.start(1))))) for m in VERSION.finditer(line) if not re.search(r"\d\.\d+_$", _before(line, m.start()))]  # ax300_V1.0.4.128_10.0.5.zip: the first one counts
        here = [(m, named) for m, named in here if named or not (HOME.match(m[1]) or m[1].count(".") == 3 and home)]
        alone = len({m[1] for m, _ in here}) == 1
        there += [(m, named, line, alone) for m, named in here if named or not re.search(r"(released|date|dated|published|updated|\bon)\W*$", _before(line, m.start(1)), re.I) or not _dated(m[1])]
    if any(not _dated(m[1]) for m, *_ in there):  # then what looks like a date is one
        there = [x for x in there if x[1] or not _dated(x[0][1])]
    found = {}
    for m, named, line, alone in there:
        word = (m[2] or "").lower()
        if word in ("release", "build") and not m[3]:
            word = ""
        numbers = [int(n) for n in m[1].split(".")]
        kind = _kind(m, line, alone, url)
        one = {"key": [numbers + [0] * (5 - len(numbers)), RANK[word], int(m[3] or 0) if word else 0], "name": " ".join(x for x in (m[1], word, m[3] if word else "") if x), "kind": kind, "sure": named or bool(word) or len(numbers) > 2}
        if not (old := found.get(_same(one))) or not old["kind"]:
            found[_same(one)] = {**one, "sure": one["sure"] or bool(old and old["sure"])}
    # 4.7 can be a rating or a size. Next to real versions it has to be named as one, or to follow on one of them.
    sure = {tuple(v["key"][0][:2]) for v in [*found.values(), *known] if v["sure"]}
    firsts = {a for a, _ in sure}
    follows = lambda n: any((n[0], n[1] - more) in sure for more in range(4)) or n[1] == 0 and n[0] - 1 in firsts
    return [v for v in found.values() if v["sure"] or not sure or follows(v["key"][0])]


def _same(v: dict) -> tuple:
    return str(v["key"]), v["kind"] == "pre-release"


def _best(found: list[dict]) -> dict | None:
    """What counts as the newest on the first look. With three numbers it is a version for sure."""
    return max(found, key=lambda v: (v["sure"], v["name"].split()[0].count(".") > 1, v["key"]), default=None)


def _first(found: list[dict]) -> tuple[dict | None, dict | None]:
    """The newest stable one, and a pre-release if it is newer than that."""
    stable, early = (_best([v for v in found if (v["kind"] == "pre-release") == e]) for e in (False, True))
    return stable, early if early and (not stable or early["key"][0] > stable["key"][0]) else None


def newest(text: str, url: str) -> str:
    """In words, for a page that is only offered so far."""
    return " and ".join(f"{v['name']}{f' ({k})' if (k := v['kind']) else ''}" for v in _first(versions(text, url)) if v)


def _risen(now: list[dict], seen: list[dict], top: list) -> list[dict]:
    """The versions that are new: for each first number the highest, if it is higher than what was there with that number, or than all others. Stable ones and pre-releases
    each for themselves, so that a beta doesn't hide the next stable one, and another product's number on the page doesn't hide anything."""
    news, final = [], _highest([x for x in [*now, *seen] if x["kind"] != "pre-release"])
    for early in (False, True):
        old, fresh = [v for v in seen if (v["kind"] == "pre-release") == early], {}
        same, most, most_long = _highest(old), max((x["key"] for x in old), default=None), max((x["key"] for x in old if x["name"].count(".") > 1), default=None)
        for v in sorted((v for v in now if (v["kind"] == "pre-release") == early), key=lambda v: v["key"]):
            first = v["key"][0][0]
            before = same.get(first) or (most_long if v["name"].count(".") > 1 else most)
            out = early and (first in final and final[first][0] >= v["key"][0] or top[0] and top[0]["key"][0] >= v["key"][0])  # a beta of what is out already
            if (not before or v["key"] > before) and not out:
                fresh[first] = v
        news += fresh.values()
    return news


def _highest(found: list[dict]) -> dict[int, list]:
    """First number -> the highest key with it."""
    highest = {}
    for v in found:
        first = v["key"][0][0]
        highest[first] = max(highest.get(first, v["key"]), v["key"])
    return highest


def _newer(top: dict | None, news: list[dict]) -> dict | None:
    """The one of these that is the newest now. Not a fix for an older series, and rather the next number than one that is far away."""
    higher = [v for v in news if not top or v["key"] > top["key"]]
    return max(higher, key=lambda v: (bool(top) and v["key"][0][0] - top["key"][0][0] in (0, 1), v["key"]), default=None)


def _lines(text: str) -> dict[str, str]:
    """What tells one line of a page from another -> the line. A price on a line of its own goes with the line before it."""
    found, before = {}, ""
    for line in text.split("\n"):
        line = " ".join(line.split())
        letters = len(re.findall(r"[^\W\d_]", line))
        if letters < 3 and PRICE.search(line) and before:
            line = f"{before}: {line}"
        elif letters < 3 or len(line) < 6:
            continue
        else:
            before = line[:200]
        found.setdefault(hashlib.sha256(line.lower().encode()).hexdigest()[:12], line[:300])
    return found


def compare(title: str, page: dict, found: dict) -> tuple[dict, str, list[str]]:
    """(the page as it is known now, new versions in words, or else new lines that somebody has to judge)."""
    text, before = found["text"], page["versions"]
    if before is not None or page["seen"] is None and ABOUT_VERSIONS.search(title):
        now = versions(text, page["url"], before or ())
        if before is None and (now or not text):  # an empty list can fill later
            return {**page, "versions": now, "top": list(_first(now))}, "", []
        if before is not None:
            if not now and not before and len(text) < web_pages.LITTLE:
                return page, "", []  # still empty, or "No files yet"
            if not now:
                raise web_pages.CantOpen("there are no versions on the page any more")
            news = _risen(now, before, page["top"])
            stable, early = (_newer(t, [v for v in news if (v["kind"] == "pre-release") == e]) for t, e in zip(page["top"], (False, True)))
            words = [f"{v['name']} is out{KINDS[v['kind']]}." + (f" Before, it was {t['name']}." if t and v in (stable, early) else "") for v in news for t in [page["top"][v["kind"] == "pre-release"]]]
            top = [stable or page["top"][0], early or page["top"][1]]
            if top[0] and top[1] and top[1]["key"][0] <= top[0]["key"][0]:
                top[1] = None  # its final version is there
            there = {_same(v) for v in now}
            gone = sorted((v for v in before if _same(v) not in there), key=lambda v: v["key"], reverse=True)[:500]
            return {**page, "versions": [*now, *gone], "top": top}, f"{title}: {' '.join(words)}" if words else "", []
    lines = _lines(f"{text}\n{found.get('prices') or ''}")
    if not lines:
        raise web_pages.CantOpen("there is no text on the page")
    if page["seen"] is None:
        return {**page, "seen": list(lines)}, "", []
    seen, odd = set(page["seen"]), set(page["odd"])
    fresh = [words for key, words in lines.items() if key not in seen and key not in odd]
    if len(seen) >= 5 and len(seen & lines.keys()) < len(seen) / 5 and len(odd & lines.keys()) < len(lines) / 2:
        return {**page, "odd": list(lines)}, "", fresh  # quite another page, perhaps only for a day. Then its old lines aren't news tomorrow
    return {**page, "seen": list(lines), "odd": []}, "", fresh  # only what is there now: "In stock" can be news again


# ---- when, and how it stands ----

def due(w: dict, now: datetime) -> bool:
    if w["state"] != "on" or time.time() - w["tried"] < TRIED_S:
        return False
    return not w["checked"] or date.fromisoformat(w["checked"][:10]) + timedelta(days=w["every"]) <= now.date()


def often(w: dict) -> str:
    return {1: "every morning", 7: "every week"}.get(w["every"], f"every {w['every']} days")


def on_page(p: dict) -> str:
    """The newest versions on one page, in words."""
    return " and ".join(f"{v['name']}{f' ({k})' if (k := v['kind']) else ''}" for v in p["top"] or [] if v)


def describe(w: dict) -> str:
    if w["state"] == "choose":
        return w["trouble"] if w["trouble"] else "I'm looking for a page to check." if w["candidates"] is None else "Choose which page I should check." if w["candidates"] else "I found no page that I can read. Give me an address."
    versions = " and ".join(x for p in w["pages"] if (x := on_page(p)))
    when = f"checked {timers.day_name(date.fromisoformat(w['checked'][:10]))}" if w["checked"] else "not checked yet"
    stands = f"Newest: {versions}, {when}." if versions else f"{when[:1].upper()}{when[1:]}." if w["changes"] else f"Nothing new, {when}." if w["checked"] else "Not checked yet."
    return ("Paused. " if w["state"] == "paused" else "") + stands + (f" {w['trouble']}" if w["trouble"] else "")


def shown(w: dict) -> dict:
    """For the phone app and the Tasks page."""
    return {**{k: w[k] for k in ("id", "title", "state", "note", "candidates", "changes", "trouble", "checked")}, "often": often(w), "now": describe(w), "pages": [{"url": p["url"], "site": p["site"], "newest": on_page(p)} for p in w["pages"]]}


def find(who: str, words: str) -> dict:
    """The one they mean. "Stop the printer firmware" never finds the firmware of a router."""
    items = load(who)
    wanted = web_pages.words_of(words)
    items_for = [w for w in items if wanted - GENERAL <= web_pages.words_of(w["title"])]
    scores = sorted(((len(wanted & web_pages.words_of(w["title"])), w) for w in items_for), key=lambda x: -x[0])
    if not scores or not scores[0][0] or len(scores) > 1 and scores[0][0] == scores[1][0]:
        raise tasks.Refused("Ask which one they mean: " + "; ".join(w["title"] for w in items) + "." if items else "I'm not keeping an eye on anything.")
    return scores[0][1]
