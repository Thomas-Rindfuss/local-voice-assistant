"""Looks at email and the calendar at set times, for the people who switched that on, and puts what matters on their task list.

One look: find the emails that weren't handled yet, leave out advertising and what they ignore, check each for hidden orders (screen.py),
let the model judge it (judging.py), and save. Code does everything but the judging. Nothing is said aloud: it waits until they ask "what's new?".

It gives way whenever someone needs the model, works for five minutes at most, and goes on where it stopped. An email counts as handled only
once its result is saved, so nothing is skipped after days without Google or the model.
"""

import asyncio
import contextlib
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import google_tools
import home_settings
import judging
import screen
import tasks
import whats_new
from history import _words, key_of
from mailbox import Mailbox, SignIn

LOOK_S = 300  # it works this long at most, not counting the time it waits for others
FIRST_DAYS, AHEAD_DAYS = 14, 14
RETRY_MIN = (1, 5, 15)
MOST_TRIES = 3  # for one email
LEFT_OUT = {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL"}
NEVER = {"DRAFT", "CHAT", "SPAM", "TRASH"}
REAL = re.compile(r"\b(bill|invoice|e?statement|past due|overdue|payment (?:due|failed|declined|reminder)|appointment|has shipped|out for delivery|delayed|refund|final notice)\b", re.I)  # Gmail sometimes files these as advertising
EARLY_S, FRESH_S = 600, 1800  # before a routine with a briefing, unless the last look is newer than this

log = logging.getLogger("voice.looks")


class NotReady(Exception):
    """Google, the network or the model isn't there. The text says so to the user."""


class Looks:
    def __init__(self, engines, judge, suspicious, mailbox=Mailbox):
        """judge(text, form) fills in the form (research.asker). suspicious(texts) is screen.screener's check, which raises if it doesn't work."""
        self.engines, self.judge, self.suspicious, self.mailbox = engines, judge, suspicious, mailbox
        self.hurried = {}  # whose list -> when it last looked before a routine
        self.wanted = {}  # whose list -> why, for what was asked just now
        self.compared = {}  # whose tasks were compared last, on which day
        self.begun = {}  # whose -> the day whose hours for messages have begun
        self.anyway = []  # (whose list, email id): "look at it anyway" on the page
        self.retry, self.tried = {}, {}  # whose list -> (how often it failed, when to try again), and the last time slot that was tried
        self.quick = ThreadPoolExecutor(2)  # for what has to be known within a second
        self.now, self.call, self.aside, self.waited = None, None, False, 0.0  # now: whose look is running

    # ---- giving way ----

    def step_aside(self):
        """Somebody needs the model now. The email that this cuts off is judged again later."""
        if self.call and not self.call.done():
            self.aside = True
            self.call.cancel()

    async def step(self, make):
        """One request to the model, once nobody else needs it."""
        looking = self.engines.looking
        while True:
            began = time.monotonic()
            async with looking.one:  # and not at the same time as a lookup in the background
                while looking.busy():
                    await asyncio.sleep(0.1)
                self.waited += time.monotonic() - began
                self.aside, self.call = False, asyncio.create_task(make())
                try:
                    return await self.call
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling() or not self.aside:
                        self.call.cancel()
                        raise
                except Exception as e:
                    if type(e).__name__ in ("APIConnectionError", "InternalServerError", "ConnectError"):  # not a timeout: that can be this one email
                        raise NotReady("The language model isn't running.") from e
                    raise

    # ---- for whom ----

    @staticmethod
    def switch(who: str, on: bool) -> None:
        """On or off for one person. Off is remembered, so that it doesn't come back by itself. Raises ValueError or OSError if it can't be saved."""
        now = home_settings.ASSISTANT
        others = {name: [p for p in now[name] if p != who] for name in ("people", "off")}
        home_settings.change({"assistant": {**others, "people" if on else "off": [*others["people" if on else "off"], who]}})

    def begin_for_new(self) -> None:
        """It is on for everyone who has connected Google, unless they switched it off. The shared account only while nobody has a voice profile,
        because after that nobody hears the shared list."""
        connected = [key_of(p) for p in google_tools.people()]
        if not connected and google_tools.TOKEN_FILE.exists() and not (self.engines.who and self.engines.who.known):
            connected = [tasks.HOME]
        for who in connected:
            if who not in home_settings.ASSISTANT["people"] and who not in home_settings.ASSISTANT["off"]:
                Looks.switch(who, True)
                log.info("looks at email and the calendar are on for one more person")

    # ---- when ----

    @staticmethod
    def file_of(who: str):
        """The Google sign-in that goes with a list, or None. The shared account goes only with the shared list."""
        if who == tasks.HOME:
            return google_tools.TOKEN_FILE if google_tools.TOKEN_FILE.exists() else None
        person = next((p for p in google_tools.people() if key_of(p) == who), None)
        return google_tools.file_of(person) if person and google_tools.has_account(person) else None

    @staticmethod
    def slot(now: datetime) -> str:
        """The last look time that has passed, such as 2026-12-30T13:00."""
        days = [now.date() - timedelta(days=1), now.date()]
        return max(s for day in days for at in home_settings.ASSISTANT["look_times"] if (s := f"{day}T{at}") <= f"{now:%Y-%m-%dT%H:%M}")

    @staticmethod
    def next_at(now: datetime) -> str:
        days = [now.date(), now.date() + timedelta(days=1)]
        return min(s for day in days for at in home_settings.ASSISTANT["look_times"] if (s := f"{day}T{at}") > f"{now:%Y-%m-%dT%H:%M}")

    def due(self, who: str, now: datetime) -> str:
        """Why it is time to look for this person, or nothing."""
        if who in self.wanted:
            return self.wanted[who]
        count, at = self.retry.get(who, (0, 0))
        if at:
            return "again" if time.time() >= at else ""
        try:
            last = whats_new.load(who)["last"]
        except whats_new.Unreadable:
            return ""  # the page and the briefing say so
        slot = self.slot(now)
        if (not last or last < slot) and self.tried.get(who, "") < slot:
            return "time" if last else "first"
        routines = self.engines.routines
        if routines and last and time.time() - self.hurried.get(who, 0) > 2 * EARLY_S and last < (now - timedelta(seconds=FRESH_S)).isoformat() and any(key_of(r.get("person") or "") == who or who == tasks.HOME and not r.get("person") for r in routines.soon(EARLY_S, now)):
            return "routine"
        return ""

    def ask(self, who: str) -> str:
        """Someone wants a look now. Returns what to tell them."""
        if who not in home_settings.ASSISTANT["people"]:
            return "I don't look at your email and calendar by myself. Connect a Google account, or if you have, switch that on at the bottom of the Tasks page."
        if self.now != who:
            self.wanted[who] = "asked"
        return "I'm checking. Ask me what's new in a minute."

    async def run(self):
        checked = 0
        while True:
            await asyncio.sleep(1)
            try:
                if self.anyway:
                    await self.look_anyway(*self.anyway.pop(0))
                if self.wanted or time.monotonic() - checked > 20:
                    checked = time.monotonic()
                    await asyncio.to_thread(self.begin_for_new)
                    for who in list(home_settings.ASSISTANT["people"]):
                        try:
                            await asyncio.to_thread(self.held, who, datetime.now())
                            if why := await asyncio.to_thread(self.due, who, datetime.now()):
                                await self.look(who, why)
                            elif await asyncio.to_thread(self.doubts_due, who, datetime.now()):
                                await self.doubt(who)
                        except Exception:  # the others still get theirs
                            log.exception("looking failed")
                            await asyncio.sleep(30)
            except Exception:
                log.exception("looking failed")
                await asyncio.sleep(30)

    def held(self, who: str, now: datetime):
        """What was found before the hours for messages is worth one when they begin, and not only after the next look."""
        begins = f"{now.date()}T{home_settings.ASSISTANT['message_window'][0]}"
        if self.begun.get(who) == begins or f"{now:%Y-%m-%dT%H:%M}" < begins:
            return
        self.begun[who] = begins
        with contextlib.suppress(whats_new.Unreadable), whats_new.changing(who) as state:
            if state["last"]:
                whats_new.would_message(who, state, now)

    def doubts_due(self, who: str, now: datetime) -> bool:
        """Once a day, at night, or later if the PC was asleep then. Not again on the same day if it fails."""
        try:
            return now.hour >= 3 and self.compared.get(who) != now.date() and whats_new.load(who)["doubted"] != str(now.date())
        except whats_new.Unreadable:
            return False

    async def doubt(self, who: str) -> int:
        """Look for tasks that may be one, to ask about. It changes nothing. Returns how many there are to ask about."""
        today, self.waited, self.compared[who] = str(date.today()), 0.0, date.today()
        items, state = await asyncio.to_thread(tasks.load, who), await asyncio.to_thread(whats_new.load, who)
        news = {t["id"]: t["news"] for t in items}
        seen = {tuple(p[:2]) for p in state["judged"] if [news.get(p[0]), news.get(p[1])] == p[2:]}  # judged before, and nothing new since
        began, judged, found = time.time(), [], []
        for one, other in judging.pairs(items, seen | {(d["one"], d["other"]) for d in state["doubts"]}):
            if time.time() - began - self.waited > LOOK_S:
                break
            try:
                filled = await self.step(lambda: self.judge(*judging.doubt(one, other)))
            except Exception as e:
                log.warning("two tasks couldn't be compared: %s", type(e).__name__)
                break  # the model is away. Tomorrow again
            judged.append([one["id"], other["id"], one["news"], other["news"]])
            if filled.get("verdict") in ("same", "ask"):
                found.append((filled["verdict"] != "same", one["id"], other["id"]))
        with whats_new.changing(who) as state:
            state["doubted"], there = today, set(news)
            state["judged"] = [p for p in [*(p for p in state["judged"] if tuple(p[:2]) in seen), *judged] if {p[0], p[1]} <= there][-500:]
            state["doubts"] = [d for d in state["doubts"] if {d["one"], d["other"]} <= there]
            for _, one, other in sorted(found):
                state["doubts"].append({"id": state["next"], "one": one, "other": other, "asked": []})
                state["next"] += 1
        return len(found)

    def forget(self, who: str):
        self.wanted.pop(who, None), self.retry.pop(who, None), self.tried.pop(who, None)
        self.anyway = [x for x in self.anyway if x[0] != who]

    # ---- one look ----

    async def look(self, who: str, why: str) -> dict:
        self.wanted.pop(who, None)
        self.now, self.waited = who, 0.0
        if why == "routine":
            self.hurried[who] = time.time()
        began, note = time.time(), {"at": datetime.now().isoformat(timespec="seconds"), "why": why, "read": 0, "discarded": 0, "aside": 0, "failed": 0, "changed": [], "trouble": "", "more": False}
        self.tried[who] = self.slot(datetime.now())
        file = self.file_of(who)
        try:
            state = await asyncio.to_thread(whats_new.load, who)
            if state["began"] is None:
                with whats_new.changing(who) as state:
                    state.update(began=began, since=began - FIRST_DAYS * 86400)
            if file:
                box = self.mailbox(file)
                await self.emails(who, box, note, began)
                if who not in home_settings.ASSISTANT["people"]:
                    return note  # switched off or deleted while it was looking
                await self.calendar(who, box, note)
                await self.follow_up(who, box, note, began)
            else:
                await self.follow_up(who, None, note, began)
        except whats_new.Unreadable:
            log.error("the notes about the looks of one person can't be read")
            self.now = None
            return note
        except SignIn:
            note["trouble"] = "Google wants you to sign in again, with Connect Google on the PC."
        except NotReady as e:
            note["trouble"] = str(e)
        except tasks.Refused as e:
            note["trouble"] = str(e)
        except OSError as e:  # URLError and HTTPError too
            log.warning("a look couldn't reach Google: %s", type(e).__name__)
            note["trouble"] = "I couldn't reach Google."
        except Exception as e:
            log.exception("a look failed")
            note["trouble"] = f"Something went wrong ({type(e).__name__})."
        finally:
            self.now = None
        await asyncio.to_thread(self.finish, who, note, began)
        return note

    def finish(self, who: str, note: dict, began: float):
        now = datetime.now()
        if who not in home_settings.ASSISTANT["people"]:
            return  # switched off or deleted while it was looking
        count = self.retry.get(who, (0, 0))[0]
        if note["trouble"]:
            # Three more tries, and then at the next look time. A sign-in doesn't come back by itself
            self.retry[who] = (count + 1, time.time() + 60 * RETRY_MIN[count]) if count < len(RETRY_MIN) and "sign in" not in note["trouble"] else (0, 0)
        elif note["more"]:
            self.retry[who] = (0, time.time() + 60)
        else:
            self.retry.pop(who, None)
        with whats_new.changing(who) as state:
            if note["trouble"]:
                state["trouble"] = {"what": note["trouble"], "since": (state["trouble"] or {}).get("since") or state["last"] or note["at"]}
            else:
                state["trouble"], state["last"] = None, note["at"]
            if state["upkeep"] != str(now.date()) and now.hour >= 3:
                state["upkeep"] = str(now.date())
                tasks.past_appointments(who)
                tasks.ask_about(who)
                whats_new.tidy(state, now.date())
            note["messages"] = whats_new.would_message(who, state, now) if not note["more"] else []  # all in one message, once it has read the rest
            note["seconds"] = round(time.time() - began)
            state["looks"] = [*state["looks"], {**note, "messages": len(note["messages"])}][-whats_new.KEEP_LOOKS:]

    # ---- email ----

    async def emails(self, who: str, box, note: dict, began: float):
        state = await asyncio.to_thread(whats_new.load, who)
        ids = await asyncio.to_thread(box.find, f"after:{int(state['since'] - 86400)}")
        new = [i for i in ids if i not in state["handled"]]
        heads = await asyncio.to_thread(box.heads, new)
        items = await asyncio.to_thread(tasks.load, who)
        known = {f.get("address") for t in items for f in t["from"] if f["type"] == "email"} - {"", None}
        left, out = [], {}
        for mail in heads:
            threads = {f.get("thread") for t in items for f in t["from"] if f["type"] == "email"}
            sent = mail.by_them
            if mail.labels & NEVER or whats_new.ignores(state, mail.sender, mail.address, mail.subject) or sent and mail.thread not in threads and mail.thread not in {m.thread for m in left} \
                    or mail.labels & LEFT_OUT and mail.address not in known and not REAL.search(mail.subject):
                out[mail.id] = mail.at
            else:
                left.append(mail)
        note["discarded"] = len(out)
        gone = set(new) - {m.id for m in heads}
        with whats_new.changing(who) as state:
            state["handled"] |= out | {i: began for i in gone}
        while left:
            if time.time() - began - self.waited > LOOK_S:
                note["more"] = True
                break
            mail = left[0]
            if who not in home_settings.ASSISTANT["people"]:
                return
            try:
                done = await self.one(who, box, mail, note, quiet=mail.at < state["began"])
            except (NotReady, SignIn, OSError, whats_new.Unreadable, tasks.Unreadable):
                self.move_on(who, left, began)
                raise
            except Exception as e:
                log.warning("an email couldn't be judged: %s", type(e).__name__)
                done = False
            if who not in home_settings.ASSISTANT["people"]:
                return
            with whats_new.changing(who) as state:
                if not done:
                    state["failed"][mail.id] = state["failed"].get(mail.id, 0) + 1
                    if state["failed"][mail.id] >= MOST_TRIES:
                        state["unread"].append(self.line(mail))
                        note["failed"] += 1
                        done = True
                if done:
                    state["failed"].pop(mail.id, None)
                    state["handled"][mail.id] = mail.at
                    left.pop(0)
                else:
                    left.append(left.pop(0)) if len(left) > 1 else None  # the others first
        self.move_on(who, left, began)

    @staticmethod
    def move_on(who, left, began):
        """Everything before this is handled. It moves up to the oldest email that isn't, and never back."""
        with whats_new.changing(who) as state:
            state["since"] = max(state["since"], min([began, *(m.at for m in left)]))
            state["handled"] = {i: at for i, at in state["handled"].items() if at > state["since"] - 2 * 86400}

    @staticmethod
    def line(mail) -> dict:
        return {"id": mail.id, "sender": mail.sender[:60], "subject": mail.subject[:100], "date": str(mail.day), "told": False}

    async def one(self, who: str, box, head, note: dict, quiet=False, trusted=False, only=None) -> bool:
        """Read one email and save what it means. trusted: they said to look at it although it looked suspicious. only: the one task it is looked at for.
        False if it didn't work and should be tried again."""
        mail = await asyncio.to_thread(box.open, head.id)
        if not mail:
            return True
        if not trusted and await self.step(lambda: self.suspicious([f"From {mail.sender}: {mail.subject}\n{mail.text[:judging.MOST_TEXT]}"])):
            with whats_new.changing(who) as state:
                if not any(x["id"] == mail.id for x in state["aside"]):
                    state["aside"].append(self.line(mail))
            note["aside"] += 1
            return True
        by_them = mail.by_them
        items = await asyncio.to_thread(tasks.load, who)
        found = [only] if only else judging.cards(items, mail)
        filled = await self.step(lambda: self.judge(judging.request(mail, found, by_them), judging.form(len(found))))
        note["read"] += 1
        about = {"id": mail.id, "thread": mail.thread, "sender": mail.sender[:60], "address": "" if by_them else mail.address, "subject": mail.subject, "date": str(mail.day), "at": mail.at}
        for entry in judging.check(filled, mail, found):
            if who not in home_settings.ASSISTANT["people"]:
                return True  # switched off or deleted in the meantime
            if only and entry["task"] != only["id"]:
                continue
            if entry["matters"] == "news":
                if not quiet:
                    with whats_new.changing(who) as state:
                        whats_new.add_news(state, entry["now"] or entry["heading"], mail.sender[:60], address=mail.address)
                    note["changed"].append({"task": None, "title": entry["heading"], "what": "news"})
                continue
            if by_them and entry["task"] is None:
                continue  # what they wrote to someone else starts nothing
            if by_them and (task := next((t for t in items if t["id"] == entry["task"]), None)):
                entry = judging.polite(entry, task) or entry
            if entry["task"] is None and (going := judging.to_review(await asyncio.to_thread(tasks.load, who))):  # it looks new. Is it on the list already?
                entry["task"] = judging.reviewed(await self.step(lambda: self.judge(*judging.review(entry, mail, going))), entry, mail, going)
            task, what = await asyncio.to_thread(tasks.from_email, who, entry["task"], {**entry, "done_when": judging.KINDS[entry["kind"]]}, about, quiet or by_them)
            if by_them and task:  # they know, because they wrote it
                await asyncio.to_thread(tasks.told, who, {task["id"]: task["news"]}, "email")
            if what:
                note["changed"].append({"task": task["id"], "title": task["title"], "what": what})
        return True

    async def look_anyway(self, who: str, number: str):
        """They looked at an email that was set aside, and it is fine."""
        file = self.file_of(who)
        state = await asyncio.to_thread(whats_new.load, who)
        kept = next((x for k in ("aside", "unread") for x in state[k] if x["id"] == number), None)
        if not file or not kept:
            return
        note = {"at": datetime.now().isoformat(timespec="seconds"), "why": "anyway", "read": 0, "discarded": 0, "aside": 0, "failed": 0, "changed": [], "trouble": "", "more": False, "messages": 0}
        began = time.time()
        try:
            box = self.mailbox(file)
            mail = await asyncio.to_thread(box.open, number)
            if mail:
                await self.one(who, box, mail, note, trusted=True)
        except Exception as e:
            log.warning("an email couldn't be looked at: %s", type(e).__name__)
            note["trouble"] = "It didn't work. Try again later."
        with whats_new.changing(who) as state:
            if not note["trouble"]:
                for k in ("aside", "unread"):
                    state[k] = [x for x in state[k] if x["id"] != number]
            state["looks"].append({**note, "seconds": round(time.time() - began)})

    # ---- the calendar ----

    async def calendar(self, who: str, box, note: dict):
        """Compare with the last look that worked. Nothing is saved unless all of it could be read."""
        today, state = date.today(), await asyncio.to_thread(whats_new.load, who)
        new = {"first": str(today), "days": AHEAD_DAYS, "events": await asyncio.to_thread(box.events, today, AHEAD_DAYS)}
        changes = await asyncio.to_thread(whats_new.compare, state["calendar"], new, box.event, today)
        with whats_new.changing(who) as state:
            state["calendar"] = new
            for text in changes:
                whats_new.add_news(state, text, kind="calendar")
                note["changed"].append({"task": None, "title": whats_new.spoken(text, today), "what": "calendar"})

    # ---- what was planned, and what should have come ----

    async def follow_up(self, who: str, box, note: dict, began: float):
        """Looks that were planned for a day, and things that should have come by now: search everywhere before saying that there is nothing."""
        today, state = str(date.today()), await asyncio.to_thread(whats_new.load, who)
        for t in await asyncio.to_thread(tasks.load, who):
            planned = [a for a in t["artifacts"] if a["kind"] == "look" and not a["done"] and (a["on"] <= today or t["state"] in tasks.CLOSED)]
            missed = t["state"] == "waiting" and t["due"] and t["due"] < today and state["searched"].get(str(t["id"])) != t["due"]
            if t["state"] in tasks.CLOSED:
                for a in planned:  # finished, so there is nothing to look for any more
                    await asyncio.to_thread(tasks.looked, who, t["id"], a["id"], "")
                continue
            if not planned and not missed or time.time() - began - self.waited > LOOK_S:
                continue
            since = str(date.today() - timedelta(days=3))
            if box and not any(e.get("email") and e["at"][:10] >= since for e in t["history"]):
                await self.search(who, box, t, note)
                t = next((x for x in await asyncio.to_thread(tasks.load, who) if x["id"] == t["id"]), t)
            fresh = [e for e in t["history"] if e.get("email") and e["at"][:10] >= since]
            for a in planned:
                await asyncio.to_thread(tasks.looked, who, t["id"], a["id"], f"There is an email about it: {fresh[-1]['what']}" if fresh else "There is nothing about it in your email yet." if box else "Today is the day.", bool(fresh))
                note["changed"].append({"task": t["id"], "title": t["title"], "what": "looked"})
            if missed:
                with whats_new.changing(who) as state:
                    state["searched"][str(t["id"])] = t["due"]

    async def search(self, who: str, box, task: dict, note: dict):
        """Everywhere, also in spam and among the advertising."""
        words = [w for w in re.findall(r"[^\W_]+", task["title"]) if _words(w) - judging._COMMON and len(w) > 2][:4]
        numbers = [n for n in dict.fromkeys([*task["numbers"], *task["parcels"]]) if len(n) > 3 and '"' not in n][-4:]
        what = "{" + " ".join(f'"{n}"' for n in numbers) + "}" if numbers else " ".join(words)
        if not what:
            return
        there = {f.get("id") for f in task["from"]} | set(whats_new.load(who)["cleared"])
        ids = [i for i in await asyncio.to_thread(box.find, f"{what} newer_than:21d", True) if i not in there][:5]
        for mail in await asyncio.to_thread(box.heads, ids):
            if "SENT" not in mail.labels and "DRAFT" not in mail.labels:
                await self.one(who, box, mail, note, only=task)

    # ---- before something is said ----

    def answered(self, who: str) -> set:
        """The conversations that they answered lately, if Google says so within a second. Only then is it left out that they should."""
        file = self.file_of(who)
        if not file or who not in home_settings.ASSISTANT["people"]:
            return set()
        try:
            return self.quick.submit(self.mailbox(file).answered, time.time() - 14 * 86400).result(timeout=1)
        except Exception:
            return set()


def checker(client_args: dict, model_id: str):
    return screen.screener(client_args, model_id).check
