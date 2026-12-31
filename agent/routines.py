"""Routines: a few steps that run when someone says a phrase, or at a set time.

Each one is a JSON file in data/routines, which can also be edited by hand. A change counts at once, without a restart.

    {
      "name": "Good night",
      "description": "Turns off the kitchen and sets the bedroom low",
      "phrases": ["good night", "time for bed"],
      "time": "22:00",
      "days": "weekdays",
      "speak_on": "Bedroom",
      "steps": [
        {"do": "turn off the kitchen lights"},
        {"ask": "What's the weather tomorrow? One sentence."},
        {"say": "Sleep well."}
      ]
    }

Only name and steps are needed. A step is one of:
    do    a command that the rules in quick.py understand
    ask   a request for the language model
    say   words to say as they are
    brief tells what is new, as if they had asked "what's new?", for the person of the routine. Its words don't matter
days is "daily", "weekdays", "weekends" or a list of days. speak_on is an Echo's name, a list of names, or "all".
person: only this person's voice can start or change it. "on": false switches it off for now.

Which routine is meant is decided here, by code. The model never runs one: it can only look them up and suggest a change,
and a change is saved by code once the user has said yes.
"""

import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from strands import tool

import google_tools
import timers
from history import key_of
from quick import tidy

KINDS = {"do": "", "ask": "ask the assistant: ", "say": "say: ", "brief": "tell what's new"}
BRIEF = "what's new"  # what a brief step has as its words
FIELDS = {"name", "description", "phrases", "time", "days", "speak_on", "person", "on", "steps"}
MAX_STEPS, MAX_ROUTINES = 20, 100
LATE_S = 600  # a routine that is later than this, because the PC was asleep, is skipped
OFFER_S = 60  # how long a "yes" is still about the question it asked
PRIVATE = re.compile(r"\b(e-?mails?|mails?|inbox|calendars?|appointments?|meetings?|agenda|schedule|events?|packages?|parcels?|shipments?|deliver(?:y|ies)|tracking|my orders?)\b", re.I)
NEAR = 0.84  # this alike, it asks "did you mean"
DAY_SETS = {"daily": range(7), "weekdays": range(5), "weekends": range(5, 7)}
FILLER = {"the", "my", "a", "an", "is", "it", "to", "some"}
TELLING = set("on off up down open close closed start stop begin end in out not no dont morning evening afternoon "
              "everything all".split())  # if one of these differs, it is something else, however alike it looks
ABOUT = set("routine routines change delete edit remove rename create make add new what when which does list show".split())
ASKING = set("is are was were did does what when why who how should has have will".split())
RUN = [re.compile(p) for p in (r"(?:run|start|play|do|begin|activate|launch) (?:the |my )?(?P<name>.+?)(?: routine)?",
                               r"(?:the |my )?(?P<name>.+) routine")]
YES = re.compile(r"(?!jarvis$)(?:(?:yes|yeah|yep|yup|sure|correct|right|ok|okay|please|do it|do that|go ahead|save it|save that|sounds good|"
                 r"that is right|thats right|that is correct|thats correct|perfect|looks good|it is|jarvis)(?: |$))+")
NO = re.compile(r"(?!jarvis$)(?:(?:no|nope|nah|thanks|thank you|dont|do not|save it|save that|cancel|cancel that|leave it|forget it|jarvis)(?: |$))+")

log = logging.getLogger("voice.routines")


def plain_words(text: str) -> str:
    """As YES and NO expect it."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower().replace("'", "").replace("’", ""))).strip()


def key(text: str) -> str:
    """What has to be the same for two phrases to be the same: not small words, spaces or a plural."""
    words = [w for w in re.findall(r"[^\W_]+", tidy(text)[0]) if w not in FILLER]
    return "".join(w.rstrip("s") if len(w) > 3 else w for w in words)


def days_of(routine: dict) -> set[int]:
    days = routine.get("days") or "daily"
    if isinstance(days, str) and days.lower() in DAY_SETS:
        return set(DAY_SETS[days.lower()])
    return {timers.DAYS.index(d.strip().lower()) for d in ([days] if isinstance(days, str) else days)}


def phrases_of(routine: dict) -> list[str]:
    """What starts it. With neither a phrase nor a time, its name does."""
    return routine.get("phrases") or ([] if routine.get("time") else [routine["name"]])


def problem(routine) -> str:
    """What is wrong with it, or nothing."""
    if not isinstance(routine, dict):
        return "it should start with { and end with }"
    if unknown := set(routine) - FIELDS:
        return f"there is no field called {', '.join(sorted(map(str, unknown)))}"
    for field in ("name", "description", "person"):
        if not isinstance(routine.get(field) or "", str):
            return f"{field} should be text"
    if not key(routine.get("name") or ""):
        return "it needs a name"
    if not isinstance(routine.get("on", True), bool):
        return "on should be true or false"
    phrases = routine.get("phrases") or []
    if not isinstance(phrases, list) or not all(isinstance(p, str) and len(key(p)) >= 3 for p in phrases):
        return "phrases should be a list of phrases, each at least a word long"
    if at := routine.get("time"):
        if not isinstance(at, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
            return "time should look like 07:30 or 22:00"
    try:
        if not days_of(routine):
            return "days is empty"
    except (ValueError, AttributeError, TypeError):
        return "days should be daily, weekdays, weekends or a list of days such as monday"
    where = routine.get("speak_on") or []
    if not isinstance(where, str) and not (isinstance(where, list) and all(isinstance(w, str) for w in where)):
        return "speak_on should be the name of an Echo, a list of names, or all"
    steps = routine.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        return f"it needs between 1 and {MAX_STEPS} steps"
    for number, step in enumerate(steps, 1):
        if not (isinstance(step, dict) and len(step) == 1 and set(step) <= set(KINDS)
                and all(isinstance(v, str) and (v.strip() or k == "brief") for k, v in step.items())):
            return f'step {number} should be one of {{"do": "..."}}, {{"ask": "..."}}, {{"say": "..."}} or {{"brief": "what\'s new"}}'
    return ""


def _listed(items, last="and") -> str:
    items = list(items)
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}" if items else ""


def when(routine: dict) -> str:
    if not routine.get("time"):
        return ""
    days = days_of(routine)
    named = {7: "every day"}.get(len(days)) or ("on weekdays" if days == set(range(5)) else "at weekends" if days == {5, 6} else
                                               "on " + _listed(timers.DAYS[d].capitalize() for d in sorted(days)))
    return f"at {timers.clock(datetime.strptime(routine['time'], '%H:%M'))} {named}"


def describe(routine: dict) -> str:
    """All of it in plain words, to be read out."""
    starts = [when(routine)] if routine.get("time") else []
    if phrases := phrases_of(routine):
        starts.append("when someone says " + _listed((f'"{p}"' for p in phrases), "or"))
    steps = _listed((KINDS[kind] + (words.strip().rstrip(".") if kind != "brief" else "") for step in routine["steps"] for kind, words in step.items()), "then")
    text = f"{routine['name']} runs {' and '.join(starts)}. It does this: {steps}."
    if routine.get("speak_on"):
        where = routine["speak_on"]
        text += f" It speaks on {'all Echos' if where == 'all' else where if isinstance(where, str) else _listed(where)}."
    if routine.get("person"):
        text += f" Only {routine['person']} can start or change it."
    return text + (" It is switched off." if routine.get("on") is False else "")


class Book:
    """All the routines. `understood` tells whether the rules can carry out a command."""

    def __init__(self, data, understood=lambda text: True):
        self.folder, self.state_file, self.understood = data / "routines", data / "routines-state.json", understood
        self.offers = {}  # Echo -> (what a "yes" would do, the routine, its file, when it was asked)
        self.files, self.broken = {}, {}
        try:
            self.state = json.loads(self.state_file.read_text(encoding="utf-8"))
            float(self.state.get("checked", 0)), dict(self.state.get("ran", {}))
        except (OSError, ValueError, TypeError, AttributeError):
            self.state = {}

    # ---- files ----

    def all(self) -> list[tuple]:
        """[(file, routine)], as they are on the disk now."""
        found, broken = {}, {}
        for file in sorted(self.folder.glob("*.json")):
            try:
                changed = file.stat().st_mtime_ns
                old = self.files.get(file)
                if old and old[0] == changed:
                    found[file] = old
                    continue
                routine = json.loads(file.read_text(encoding="utf-8-sig"))
                wrong = problem(routine)
            except OSError:
                continue
            except ValueError as e:
                wrong = f"it isn't valid JSON: {e}"
            if wrong:
                broken[file.name] = wrong
                if self.broken.get(file.name) != wrong:
                    print(f"The routine in {file.name} is left out: {wrong}", flush=True)
            else:
                found[file] = (changed, routine)
        self.files, self.broken = found, broken
        return [(file, routine) for file, (_, routine) in found.items()]

    def _write(self, file, content):
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.with_suffix(".tmp")
        temporary.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(file)
        self.files.pop(file, None)  # two changes at nearly the same moment have the same time, so don't rely on that

    def save(self, routine, file=None):
        if file is None:
            slug = re.sub(r"[^a-z0-9]+", "-", routine["name"].lower()).strip("-")[:50] or "routine"
            names = [slug] + [f"{slug}-{n}" for n in range(2, MAX_ROUTINES + 2)]
            file = next(f for n in names if not (f := self.folder / f"{n}.json").exists())
        self._write(file, routine)

    # ---- which one is meant ----

    def _phrases(self):
        for _, routine in self.all():
            if routine.get("on") is not False:
                for phrase in phrases_of(routine):
                    yield key(phrase), phrase, routine
                yield key(routine["name"]) + " by name", routine["name"], routine

    def match(self, text: str):
        """("run", routine) if this is certainly a routine, else None."""
        plain, question = tidy(text)
        first = plain.split()[:1]
        asks = question and first and first[0] in ASKING  # "Is it time for bed?" doesn't mean "time for bed"
        wanted = {key(text)} | {key(m["name"]) + " by name" for p in RUN if (m := p.fullmatch(plain))}
        found = next((r for k, phrase, r in self._phrases() if k and k in wanted and not (asks and tidy(phrase)[0].split()[:1] != first)), None)
        return ("run", found) if found else None

    def near(self, text: str, place: str):
        """("say", a question) if this could be a routine that was misheard, else None."""
        plain, question = tidy(text)
        named = next((m["name"] for p in RUN if "routine" in plain and (m := p.fullmatch(plain))), None)
        words = set((named or plain).split())
        if question or words & ABOUT:
            return None
        best, wanted = (0, None), key(named or plain)
        for _, phrase, routine in self._phrases():
            other = set(tidy(phrase)[0].split())
            if any(w in TELLING or w.isdigit() for w in words ^ other):
                continue
            best = max(best, (SequenceMatcher(None, wanted, key(phrase)).ratio(), routine), key=lambda b: b[0])
        if best[0] < NEAR:
            return None
        self.offers[place] = ("run", best[1], None, time.monotonic())
        return "say", f"Did you mean your {best[1]['name']} routine?"

    def answer(self, text: str, place: str):
        """If it just asked something, what this answer to it means. Anything but yes or no drops the question."""
        what, routine, file, asked = self.offers.pop(place, (None, None, None, 0))
        if not what or time.monotonic() - asked > OFFER_S:
            return None
        plain = plain_words(text)
        if YES.fullmatch(plain):
            if what == "run":
                return "run", routine
            try:
                if what == "delete":
                    file.unlink(missing_ok=True)
                    return "say", f"I deleted the {routine['name']} routine."
                self.save(routine, file)
            except OSError:
                log.exception("the routine couldn't be saved")
                return "say", "Sorry, I couldn't save that."
            return "say", f"Saved.{' It runs ' + when(routine) + '.' if routine.get('time') and routine.get('on') is not False else ''}"
        if NO.fullmatch(plain):
            return "say", "Okay." if what == "run" else "Okay, I didn't change anything."
        return None

    def asked(self, place: str):
        """The question has been spoken now, so the time to answer it starts."""
        if offer := self.offers.get(place):
            self.offers[place] = (*offer[:3], time.monotonic())

    def forget(self, place: str):
        self.offers.pop(place, None)

    # ---- time ----

    def due(self, now: float | None = None) -> list[dict]:
        """The routines whose time has come since this was last asked."""
        now = time.time() if now is None else now
        checked = self.state.get("checked", now)
        if 0 < checked - now < LATE_S:
            return []  # the clock was put back a little: wait, so that nothing runs twice
        since = min(max(checked, now - LATE_S), now)
        found, today = [], date.fromtimestamp(now)
        for _, routine in self.all():
            if not routine.get("time") or routine.get("on") is False:
                continue
            for day in (today - timedelta(days=1), today):
                at = datetime.combine(day, datetime.strptime(routine["time"], "%H:%M").time()).timestamp()
                if since < at <= now and day.weekday() in days_of(routine):
                    found.append((at, routine))
        # Written down before they run, so that a restart never runs one twice.
        minute, self.state["checked"] = int(self.state.get("checked", 0) // 60), now
        if found or int(now // 60) != minute:
            self._keep_state()
        return [r for _, r in sorted(found, key=lambda f: f[0])]

    def soon(self, seconds: float, now: datetime | None = None) -> list[dict]:
        """The routines with a briefing that start within this time."""
        now = now or datetime.now()
        found = []
        for _, r in self.all():
            if r.get("time") and r.get("on") is not False and any("brief" in step for step in r["steps"]):
                for day in (now.date(), now.date() + timedelta(days=1)):
                    if day.weekday() in days_of(r) and 0 < (datetime.combine(day, datetime.strptime(r["time"], "%H:%M").time()) - now).total_seconds() <= seconds:
                        found.append(r)
        return found

    def ran(self, routine: dict, trouble: str = ""):
        self.state.setdefault("ran", {})[routine["name"]] = [time.time(), trouble[:300]]
        self._keep_state()

    def _keep_state(self):
        try:
            self._write(self.state_file, self.state)
        except OSError:
            log.exception("couldn't write down which routines ran")

    def last(self, routine: dict) -> str:
        at, trouble = self.state.get("ran", {}).get(routine["name"], (0, ""))
        if not at:
            return "Hasn't run yet."
        moment = datetime.fromtimestamp(at)
        away = (date.today() - moment.date()).days
        day = {0: "today", 1: "yesterday"}.get(away, f"{moment:%A, %B} {moment.day}")
        return f"Last ran {day} at {timers.clock(moment)}{', with a problem: ' + trouble if trouble else ''}."

    def wrong(self, new: dict, file=None) -> str:
        """What stops this routine from being saved, or nothing. file is the one it replaces."""
        if found := problem(new):
            return f"{found}."
        old = next((r["steps"] for f, r in self.all() if f == file), [])  # a device that is unplugged now mustn't stop other changes
        for number, step in enumerate(new["steps"], 1):
            if "do" in step and step not in old and not self.understood(step["do"]):
                return (f'step {number}, "{step["do"].strip()}", isn\'t a simple command for a known light, fan or timer. '
                        'Use the exact names of the devices, or let the assistant do it with an "ask" step.')
        others = [r for f, r in self.all() if f != file]
        if len(others) >= MAX_ROUTINES:
            return "there are too many routines already."
        taken = {key(p): r["name"] for r in others for p in phrases_of(r)}
        if clash := next((p for p in phrases_of(new) if key(p) in taken), None):
            return f'"{clash}" already starts the routine {taken[key(clash)]}.'
        if key(new["name"]) in {key(r["name"]) for r in others}:
            return "another routine has that name."
        return ""

    def renamed(self, old: str, new: str):
        """Keep when it last ran."""
        ran = self.state.get("ran", {})
        if old != new and old in ran:
            ran[new] = ran.pop(old)
            self._keep_state()

    # ---- for the model ----

    def _named(self, name: str) -> list[tuple]:
        wanted, routines = key(name.lower().replace("routine", "")), self.all()
        exact = [(f, r) for f, r in routines if wanted in {key(r["name"]), *map(key, phrases_of(r))}]
        return exact or [(f, r) for f, r in routines if wanted and wanted in key(r["name"])]

    def edited(self, old, name, description="", phrases=None, time_24h="", days="", steps=None, speak_on="", new_name="", switched_on=None) -> dict:
        """The routine with what the model gave filled in. old is None for a new one. It isn't checked yet."""
        new = dict(old or {"name": name.strip()[:60], "description": ""})
        if new_name.strip():
            new["name"] = new_name.strip()[:60]
        if description.strip():
            new["description"] = description.strip()[:200]
        if phrases is not None:
            new["phrases"] = [p.strip() for p in phrases if p.strip()]
        if time_24h.strip():
            new["time"] = "" if time_24h.strip().lower() == "none" else time_24h.strip().zfill(5)
        if days.strip():
            listed = [d for d in re.split(r"[,\s]+(?:and\s+)?", days.strip().lower()) if d]
            new["days"] = listed[0] if len(listed) == 1 and listed[0] in DAY_SETS else listed
        if speak_on.strip():
            new["speak_on"] = "all" if speak_on.strip().lower() == "all" else speak_on.strip()
        if switched_on is not None:
            new["on"] = switched_on
        if steps is not None:
            new["steps"] = []
            for step in filter(None, map(str.strip, steps)):
                if re.match(r"brief\b", step, re.I):
                    new["steps"].append({"brief": BRIEF})
                    continue
                m = re.match(r"(do|ask|say)\s*:\s*(.+)", step, re.I | re.S)
                kind, words = (m[1].lower(), m[2]) if m else ("do" if self.understood(step) else "ask", step)
                new["steps"].append({kind: words})
        return new

    def tools(self, person: str | None = None, known=lambda: ()) -> list:
        """person is who is speaking, and known gives the people whose voices are known."""

        def allowed(routine):
            owner = routine.get("person")
            if google_tools.has_account(owner):
                return key_of(google_tools.reader() or "") == key_of(owner)  # it may read their email
            return not owner or key_of(owner) == key_of(person or "") or not known() or not timers.here

        def told(routine, short=False):
            if not allowed(routine):
                return f"{routine['name']}: personal. Only {routine['person']} can hear what it does, start it or change it."
            return f"{routine['name']}: {routine.get('description') or describe(routine)} {when(routine)}" if short else \
                f"{describe(routine)} {self.last(routine)}"

        @tool
        def find_routines(about: str = "") -> str:
            """Look up the user's routines: saved steps that run when someone says a phrase, or at a set time. You can't run one: tell the user the phrase.

            Args:
                about: A word or two to look for, such as "lights" or "good night". Leave empty for all of them.
            """
            words = [w.rstrip("s") for w in re.findall(r"[^\W_]+", about.lower()) if w not in FILLER | {"routine", "routines", "for", "that", "at", "of", "and"}]
            everything = [r for _, r in self.all()]
            score = {id(r): sum(w in (f"{r.get('description', '')} {describe(r)}" if allowed(r) else r["name"]).lower() for w in words)
                     for r in everything}
            best = max(score.values(), default=0)
            found = [r for r in everything if score[id(r)] == best] if words and best else everything
            lines = [told(r, short=len(found) > 5) for r in found]
            if words and not best and everything:
                lines.insert(0, "None matches that. These are all of them:")
            lines += [f"The file {name} is left out, because {wrong}." for name, wrong in self.broken.items()]
            return "\n".join(lines) or "There are no routines yet."

        @tool
        def change_routine(name: str, description: str = "", phrases: list[str] | None = None, time_24h: str = "", days: str = "",
                           steps: list[str] | None = None, speak_on: str = "", new_name: str = "", switched_on: bool | None = None,
                           delete: bool = False) -> str:
            """Make a routine, or change or delete one. For a change, give its name and only what is different. Use it at once, also to delete,
            without asking the user first: it changes nothing by itself, and tells you what to ask them. It is only done when they say yes.

            Args:
                name: Its name, such as "Good night"
                description: What it does, in one short sentence. Always give one for a new routine
                phrases: What someone says to start it. This replaces the old phrases
                time_24h: When it runs by itself, as HH:MM in 24-hour form, or "none" to take the time away
                days: "daily", "weekdays", "weekends", or days with commas between them, such as "monday, friday"
                steps: All the steps in order, each starting with "do: " for a simple command for lights, fans or timers, such as
                    "do: turn off the kitchen lights", "ask: " for something that needs thinking, email, the calendar or the weather,
                    "say: " for words to say, or "brief" to tell them what is new: what is due, and news from their tasks, email and calendar. This replaces the old steps
                speak_on: The Echo that a timed routine speaks on, or "all", or "Phone" or "Telegram" to send it to them there
                new_name: Only to give it another name
                switched_on: False to switch it off for now, True to switch it on again
                delete: True to delete it
            """
            found = self._named(name)
            if steps and description and found and key(found[0][1]["name"]) != key(name):
                found = []  # a new one, though its name is a part of another's
            if len(found) > 1:
                return "Nothing changed. Ask which one they mean: " + _listed((r["name"] for _, r in found), "or") + "."
            file, old = found[0] if found else (None, None)
            if old and not allowed(old):
                return f"Refused: only {old['person']} can change that one, and this doesn't sound like them."
            if delete or not old and not steps:
                if not old:
                    return "There is no routine with that name. " + find_routines()
                self.offers[timers.here] = ("delete", old, file, time.monotonic())
                return f"NOT deleted yet. Ask the user: Shall I delete the {old['name']} routine?"
            new = self.edited(old, name, description, phrases, time_24h, days, steps, speak_on, new_name, switched_on)
            if new.get("time") and not new.get("speak_on") and timers.here and any("do" not in s for s in new["steps"]):
                new["speak_on"] = timers.here
            # One that reads email or the calendar belongs to the person who makes it, and uses their account.
            if not new.get("person") and any(PRIVATE.search(s.get("ask", "")) for s in new.get("steps", [])):
                try:
                    google_tools.account()
                except google_tools.Refused as e:
                    return str(e)
                if owner := google_tools.reader():
                    new["person"] = owner
            if not new.get("person") and person and any("brief" in s for s in new["steps"]):
                new["person"] = person  # it tells what is on their list
            if not new.get("person") and person and any(n.lower() in str(new.get("speak_on", "")).lower() for n in timers.AWAY):
                new["person"] = person  # it goes to their chat
            if wrong := self.wrong(new, file):
                return f"Not saved: {wrong}"
            self.offers[timers.here] = ("save", new, file, time.monotonic())
            return f"NOT saved yet. Tell the user what it would do, and end with: Shall I save it? Don't say that it is set up. {describe(new)}"

        return [find_routines, change_routine]
