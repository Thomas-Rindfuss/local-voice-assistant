"""Talking with the assistant in Telegram: questions, the task list with buttons, and messages that it starts itself.

This PC fetches everything from Telegram, so nothing has to be opened in the router. Off until someone enters a bot's token on the Settings page.

    who        only linked accounts, in a private chat. A link needs a code from the Settings page, once, within ten minutes. Anyone else gets no answer
    buttons    a press is handled by code, never by the model, and only for the version of the task that was shown
    old words  what was sent more than ten minutes ago isn't done any more. It asks to send it again
    twice      what may have arrived is never sent again by itself

Bot chats aren't end-to-end encrypted: what is sent passes through Telegram's servers. The Settings page says so before anyone links.
"""

import asyncio
import contextlib
import io
import json
import logging
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta

import httpx
import numpy as np
from fastapi import APIRouter, HTTPException, Request

import home_agent
import home_settings
import qr
import tasks
import timers
import whats_new
from admin import body_of, refuse
from away import MOST_TEXT, QUESTION_GAP_S, STALE_S, TOO_LONG, Away
from windows_crypt import protect, unprotect

PLACE = "Telegram"
API = "https://api.telegram.org"
WAIT_S = 25  # how long Telegram holds a request open until something comes in
CODE_S = 600
CHECK_S = 30  # how often it looks whether there is something to send
MOST_LISTED = 20
VOICE_S, VOICE_BYTES = 60, 2_000_000  # the Echos wait for the same recogniser
TOKEN = re.compile(r"\d{5,15}:[A-Za-z0-9_-]{30,60}")
COMMANDS = {"tasks": "Your task list", "new": "What’s new?", "stop": "Stop the answer", "help": "What you can do here"}
HELP = ("Ask me anything, typed or as a voice message, just as you would aloud. /tasks shows your list with buttons, and /new tells what’s new.\n\n"
        "I can switch lights and fans from here too.")

log = logging.getLogger("voice.telegram")
logging.getLogger("httpx").setLevel(logging.WARNING)  # it would write down the address, and the token is in it
router = APIRouter()


class Trouble(Exception):
    """Telegram said no, or couldn't be reached. It never holds the address, because that has the token in it."""

    def __init__(self, code=0, wait=0, why="", maybe=False):  # maybe: it may have been done all the same
        super().__init__(f"Telegram: {code or 'no connection'}")
        self.code, self.wait, self.why, self.maybe = code, wait, why, maybe


async def ask_telegram(token: str, method: str, **given):
    try:
        async with httpx.AsyncClient(timeout=WAIT_S + 15 if method == "getUpdates" else 15) as client:
            answer = await client.post(f"{API}/bot{token}/{method}", json=given)
            found = answer.json()
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        raise Trouble from None
    except (httpx.HTTPError, ValueError):
        raise Trouble(maybe=True) from None
    if not isinstance(found, dict) or not found.get("ok"):
        found = found if isinstance(found, dict) else {}
        raise Trouble(answer.status_code, (found.get("parameters") or {}).get("retry_after", 0), str(found.get("description", ""))[:200], maybe=answer.status_code >= 500)
    return found["result"]


async def fetch_file(token: str, path: str) -> bytes:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            answer = await client.get(f"{API}/file/bot{token}/{path}")
    except httpx.HTTPError:
        raise Trouble from None
    if answer.status_code != 200 or len(answer.content) > VOICE_BYTES:
        raise Trouble(answer.status_code)
    return answer.content


def sound(content: bytes) -> np.ndarray:
    """A voice message as the recogniser wants it: one channel, 16,000 samples a second."""
    import soundfile
    with soundfile.SoundFile(io.BytesIO(content)) as f:
        audio, rate = f.read(VOICE_S * f.samplerate, dtype="float32", always_2d=True).mean(axis=1), f.samplerate
    if rate % 16000 == 0 and rate > 16000:
        step = rate // 16000
        return audio[:len(audio) // step * step].reshape(-1, step).mean(axis=1)
    return audio if rate == 16000 else np.interp(np.arange(0, len(audio), rate / 16000), np.arange(len(audio)), audio).astype(np.float32)


# ---- what is shown ----

def button(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


def short(text: str, most=40) -> str:
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def card(task: dict, more=False) -> tuple[str, list]:
    """One task and its buttons. A button carries what to do, the task's number and its version."""
    number, rev, closed = task["id"], task["rev"], task["state"] in tasks.CLOSED
    state = {"waiting": "Waiting for someone else", "done": "✓ Done", "dropped": "✕ Dropped", "later": f"Hidden until {_day(task['look_again'])}" if task["look_again"] else "Later"}.get(task["state"], "")
    due = "" if closed else tasks.due_words(task)
    lines = [task["title"], ". ".join(p[:1].upper() + p[1:] for p in (state, due) if p), task["now"], task["question"]]
    if more:
        lines += [f"Finished when: {task['done_when']}" if task["done_when"] and not closed else "", f"Number: {', '.join(task['numbers'])}" if task["numbers"] else ""]
        lines += [f"{_day(e['at'][:10])}: {e['what']}" for e in task["history"][-8:] if e["what"] != task["now"]]
        lines += ["Saved with it:"] * bool(task["finds"]) + ["• " + ", ".join(p for p in (f["what"], f["detail"], f["link"]) if p) + (" (chosen)" if f["chosen"] else "") for f in task["finds"][:10]]
    if closed or task["state"] == "later":
        rows = [[button("Put it back", f"o:{number}:{rev}")]]
    else:
        rows = [[button("Done", f"d:{number}:{rev}"), button("Later", f"l:{number}:{rev}"), button("Drop", f"x:{number}:{rev}")]]
    if not more:
        rows[-1].append(button("More", f"m:{number}"))
    return "\n".join(x for x in lines if x), rows


def _day(day: str) -> str:
    return timers.day_name(date.fromisoformat(day), date.today())


def later_row(number: int, rev: int) -> list:
    """With the day itself in the button, because "tomorrow" means something else if it is pressed a day later."""
    today = date.today()
    days = (("Tomorrow", 1), ("In 3 days", 3), ("Next week", 7))
    return [[button(name, f"u:{number}:{rev}:{today + timedelta(days=n)}") for name, n in days], [button("Back", f"b:{number}")]]


def for_question(asked: dict) -> list:
    """The buttons under "Has it arrived?" or "Are they the same thing?"."""
    if "arrival" in asked:
        return [[button("Yes, it’s here", f"y:{asked['arrival']}:{asked['due']}"), button("Not yet", f"n:{asked['arrival']}:{asked['due']}")]]
    return [[button("Yes, the same", f"s:{asked['id']}"), button("No, keep both", f"a:{asked['id']}")]]


def listing(who: str) -> tuple[str, list]:
    items = [t for t in tasks.in_order(tasks.load(who)) if t["state"] in tasks.ACTIVE]
    if not items:
        return "There is nothing on your list.", []
    left = f"\nThe other {len(items) - MOST_LISTED} are on the Tasks page." if len(items) > MOST_LISTED else ""
    return f"{len(items)} on your list. Press one to see it.{left}", [[button(short(", ".join(p for p in (t["title"], tasks.due_words(t)) if p), 60), f"m:{t['id']}")] for t in items[:MOST_LISTED]]


# ---- the connection ----

class Telegram(Away):
    place = PLACE
    phone = None  # whoever has the phone app gets there what it starts itself, and not here too

    def __init__(self, engines, call=ask_telegram, fetch=fetch_file):
        super().__init__(engines)
        self._call, self._fetch = call, fetch
        self.state = {"token": "", "bot": "", "details": True, "links": {}}  # links: whose list -> {id, name, since}
        self.trouble, self.offset, self.codes, self.silent = "", 0, {}, set()  # silent: who blocked the bot
        self.changed = asyncio.Event()
        self.asked, self.later = {}, {}  # whose -> when it last asked something by itself, and (when to try again, how often it failed)
        self.load()

    # ---- what is kept, encrypted for this Windows user ----

    @staticmethod
    def file():
        return home_agent.DATA / "telegram.bin"

    def load(self):
        try:
            if self.file().exists():
                self.state |= json.loads(unprotect(self.file().read_bytes()))
        except (OSError, ValueError):
            log.error("the Telegram connection can't be read")
            self.trouble = "The saved connection can’t be read. Enter the token again."

    def save(self):
        self.file().parent.mkdir(parents=True, exist_ok=True)
        tasks._swap(self.file(), protect(json.dumps(self.state).encode()))

    async def call(self, method: str, **given):
        return await self._call(self.state["token"], method, **given)

    # ---- who ----

    def whose(self, user: int) -> str | None:
        people = self.people()
        return next((key for key, link in self.state["links"].items() if link["id"] == user and key in people), None)

    def chat_of(self, person: str | None) -> tuple[str, int] | None:
        """Where to write to somebody, by name or key."""
        key = self.key_for(person, self.state["links"])
        return (key, self.state["links"][key]["id"]) if key and self.state["token"] else None

    def reaches(self, key: str) -> bool:
        return bool(self.state["token"]) and key in self.state["links"] and key not in self.silent

    # ---- setting it up, from the page ----

    async def connect(self, token: str) -> str:
        """Returns what is wrong, or nothing."""
        if not TOKEN.fullmatch(token):
            return "that doesn't look like a bot's token. BotFather shows it after /newbot."
        try:
            bot = await self._call(token, "getMe")
            await self._call(token, "deleteWebhook")  # otherwise nothing can be fetched
        except Trouble as e:
            return "Telegram doesn't know this token. Copy it again from BotFather." if e.code in (401, 404) else "Telegram couldn't be reached. Try again."
        same = bot["username"] == self.state["bot"]
        self.state.update(token=token, bot=bot["username"], links=self.state["links"] if same else {})
        self.save()
        self.trouble, self.offset = "", self.offset if same else 0
        with contextlib.suppress(Trouble):
            await self.call("setMyCommands", commands=[{"command": k, "description": v} for k, v in COMMANDS.items()])
        self.changed.set()
        return ""

    def disconnect(self):
        self.state.update(token="", bot="", links={})
        self.codes.clear()
        self.file().unlink(missing_ok=True)
        self.trouble = ""
        self.changed.set()

    def code_for(self, key: str) -> str:
        """The address that links the Telegram account that opens it."""
        code = secrets.token_urlsafe(16)
        self.codes = {c: k for c, k in self.codes.items() if k[0] != key} | {code: (key, time.monotonic() + CODE_S)}
        return f"https://t.me/{self.state['bot']}?start={code}"

    # ---- fetching ----

    async def run(self):
        others = [asyncio.create_task(work) for work in (self.work(), self.send_news(), self.ring())]
        try:
            while True:
                self.changed.clear()
                if not self.state["token"]:
                    await self.changed.wait()
                    continue
                fetching, other = asyncio.create_task(self.fetch()), asyncio.create_task(self.changed.wait())
                try:
                    await asyncio.wait([fetching, other], return_when=asyncio.FIRST_COMPLETED)
                    if fetching.done() and not fetching.cancelled():
                        log.error("fetching from Telegram failed", exc_info=fetching.exception())
                        await asyncio.sleep(5)
                finally:
                    for task in (fetching, other):
                        task.cancel()
                    await asyncio.gather(fetching, other, return_exceptions=True)
        finally:
            for task in others:
                task.cancel()
            await asyncio.gather(*others, return_exceptions=True)

    async def fetch(self):
        pause = 1
        while True:
            try:
                updates = await self.call("getUpdates", offset=self.offset, timeout=WAIT_S, allowed_updates=["message", "callback_query"])
                self.trouble, pause = "", 1
            except Trouble as e:
                self.trouble = ("Telegram doesn’t accept the token any more. Enter a new one." if e.code in (401, 404) else
                                "Another program is using this bot." if e.code == 409 else "Telegram can’t be reached at the moment. It keeps trying.")
                await asyncio.sleep(max(e.wait, pause))
                pause = min(60, pause * 2)
                continue
            for update in updates:
                self.offset = max(self.offset, update["update_id"] + 1)  # first, so that one that fails isn't fetched for ever
                try:
                    await self.take(update)
                except Trouble as e:
                    log.warning("an answer couldn't be sent: %s", e)
                except Exception:
                    log.exception("a message from Telegram couldn't be handled")

    async def take(self, update: dict):
        if press := update.get("callback_query"):
            return await self.pressed(press)
        message = update.get("message") or {}
        user, chat = (message.get("from") or {}), (message.get("chat") or {})
        if chat.get("type") != "private" or user.get("is_bot") or chat.get("id") != user.get("id") or not user.get("id"):
            return
        text = str(message.get("text") or "").strip()
        if text.startswith("/start ") and await self.link(text[7:].strip(), user):
            return
        key = self.whose(user["id"])
        if not key:
            return  # a stranger isn't told anything, not even that this bot works
        self.silent.discard(key)
        command = text.split("@")[0].lower()
        if command in ("/stop", "stop"):
            self.stop_for(key)
            return await self.send(key, "Okay, stopped.")
        if command in ("/start", "/help"):
            return await self.send(key, HELP)
        if command == "/tasks":
            return await self.send(key, *await self.safely(listing, key))
        if not text and not message.get("voice"):
            return await self.send(key, "I can only read text and voice messages here.")
        if any(k in message for k in ("forward_origin", "forward_date", "forward_from")):  # somebody else's words
            return await self.send(key, "I don’t act on forwarded messages, because somebody else wrote them. Tell me in your own words what you need.")
        sent = message.get("date", 0)
        if time.time() - sent > STALE_S:
            return await self.too_old(key, sent)
        try:
            self.words.put_nowait((key, "What's new?" if command == "/new" else text[:MOST_TEXT], message.get("voice"), sent, time.time()))
        except asyncio.QueueFull:
            await self.send(key, "I’m still busy with your earlier messages. Please try again in a moment.")

    async def too_old(self, key: str, sent: float):
        await self.send(key, f"I couldn’t get to this when you sent it, at {timers.clock(datetime.fromtimestamp(sent))}, so I haven’t done anything. Send it again if you still want it.")

    async def link(self, code: str, user: dict) -> bool:
        key, end = self.codes.pop(code, (None, 0))
        if not key or time.monotonic() > end or key not in self.people():
            return False
        links = {k: link for k, link in self.state["links"].items() if link["id"] != user["id"]}  # one account has one list
        name = " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()[:60]
        self.state["links"] = links | {key: {"id": user["id"], "name": name or "Telegram account", "since": datetime.now().isoformat(timespec="seconds")}}
        self.silent.discard(key)
        self.save()
        person = self.people()[key]
        await self.send(key, f"This chat is linked{f' to {person}' if person else ''} now.\n\n{HELP}")
        return True

    # ---- sending ----

    async def send(self, key: str, text: str, rows=()) -> bool:
        """As plain text, so that nothing in an email can hide an address behind other words. Buttons go under the last part."""
        link = self.state["links"].get(key)
        if not link or not self.state["token"]:
            return False
        parts = []
        while len(text) > MOST_TEXT:
            cut = max(text.rfind("\n", 0, MOST_TEXT), text.rfind(" ", 0, MOST_TEXT))
            cut = cut if cut > MOST_TEXT // 2 else MOST_TEXT
            parts.append(text[:cut])
            text = text[cut:].lstrip()
        parts.append(text)
        for i, part in enumerate(parts):
            more = {"reply_markup": {"inline_keyboard": list(rows)}} if rows and i == len(parts) - 1 else {}
            for attempt in (1, 2):
                try:
                    await self.call("sendMessage", chat_id=link["id"], text=part, link_preview_options={"is_disabled": True}, **more)  # a preview would open the address
                    break
                except Trouble as e:
                    if e.code == 403:
                        self.silent.add(key)  # they blocked the bot
                        return False
                    if attempt == 2 or e.code != 429:  # without a connection it may have arrived, so it isn't sent twice
                        raise
                    await asyncio.sleep(min(60, e.wait or 1))
        return True

    async def send_once(self, key: str, text: str, rows=()) -> bool:
        """For what it starts itself: if it isn't sure whether it arrived, that counts as sent."""
        try:
            return await self.send(key, text, rows)
        except Trouble as e:
            if not e.maybe:
                raise
            log.warning("it isn't sure that a message arrived")
            return True

    async def send_to(self, person: str | None, text: str, for_s=0, item: dict | None = None) -> bool:
        """For a routine, or for what was looked up. Without a connection it goes on trying for a while."""
        end, pause = time.monotonic() + for_s, 5
        while (found := self.chat_of(person)) and text.strip():
            try:
                return await self.send_once(found[0], text.strip())
            except Trouble as e:
                log.warning("a message couldn't be sent: %s", e)
                if e.code not in (0, 429) or time.monotonic() + pause > end:
                    return False
            await asyncio.sleep(pause)
            pause = min(60, pause * 2)
        return False

    async def safely(self, work, *given):
        """The task list, or in plain words why not."""
        try:
            return await asyncio.to_thread(work, *given)
        except (tasks.Refused, whats_new.Unreadable) as e:
            return (str(e) or "I couldn’t read my notes. The Tasks page can start them over."), []

    # ---- questions ----

    async def work(self):
        while True:
            key, *given = await self.words.get()
            try:
                await self.answer(key, *given)
            except Trouble as e:
                log.warning("an answer couldn't be sent: %s", e)
            except Exception:
                log.exception("a question from Telegram couldn't be answered")
                with contextlib.suppress(Trouble):
                    await self.send(key, "Sorry, something went wrong.")

    async def typing(self, chat: int):
        while True:
            with contextlib.suppress(Trouble):
                await self.call("sendChatAction", chat_id=chat, action="typing")
            await asyncio.sleep(4.5)

    async def answer(self, key: str, text: str, voice=None, sent=None, came=None):
        """sent: when, by Telegram's clock. came: when it got here."""
        engines, stop = self.engines, threading.Event()
        if key not in self.people() or key not in self.state["links"]:
            return  # unlinked meanwhile
        self.stop, self.running = stop, key
        typing = asyncio.create_task(self.typing(self.state["links"][key]["id"]))
        try:
            if voice:
                text = await self.hear(voice)
                if not text:
                    return await self.send(key, "I couldn’t understand that voice message.")
                await self.send(key, f"“{text}”")
            how, said = await self.think(key, text, sent, came, stop)
        finally:
            typing.cancel()
            self.running = None
        if how == "stale":
            return await self.too_old(key, sent)
        if how == "late":
            return await self.send(key, TOO_LONG)
        if how == "stopped":
            return
        heard = engines.heard.get(PLACE, [])
        said = re.sub(r"[ \t]+", " ", said).strip() or "Done."
        there = False
        try:
            there = await self.send(key, said, await asyncio.to_thread(self.under, key, heard))
        finally:
            engines.told(PLACE, there)
            if there:
                engines.replied(PLACE)
                self.shown[key] = time.time()
            else:
                self.forget(key)

    def under(self, key: str, heard: list) -> list:
        """The buttons for what an answer was about: the question at its end, or else the tasks in it."""
        rows = []
        with contextlib.suppress(tasks.Refused, whats_new.Unreadable):
            items = {t["id"]: t for t in tasks.load(key)}
            for who, what in heard:
                if who != key:
                    continue
                if (late := items.get(what.get("arrival"))) and late["due"]:
                    return for_question({"arrival": late["id"], "due": late["due"]})
                if what.get("doubt"):
                    return for_question({"id": what["doubt"]})
                rows += [[button(short(items[n]["title"], 60), f"m:{n}")] for n in what.get("tasks", {}) if n in items]
        return rows[:8]

    async def hear(self, voice: dict) -> str:
        if voice.get("duration", 0) > VOICE_S or (voice.get("file_size") or 0) > VOICE_BYTES:
            return ""
        found = await self.call("getFile", file_id=voice["file_id"])
        content = await self._fetch(self.state["token"], found["file_path"])
        try:
            audio = await asyncio.to_thread(sound, content)
        except Exception as e:  # not a sound file
            log.warning("a voice message couldn't be opened: %s", type(e).__name__)
            return ""
        text = await self.engines.transcribe(audio)
        return text.strip() if any(c.isalnum() for c in text) else ""

    # ---- buttons ----

    async def pressed(self, press: dict):
        """By code alone. Telegram shows a waiting sign until it is answered."""
        note, message = "", press.get("message") or {}
        try:
            key = self.whose((press.get("from") or {}).get("id"))
            if not key or (message.get("chat") or {}).get("id") != self.state["links"][key]["id"]:
                return
            if press.get("data") == "w":
                with contextlib.suppress(asyncio.QueueFull):
                    self.words.put_nowait((key, "What's new?", None, None, time.time()))
                return
            found = await self.safely(self.do, key, str(press.get("data") or ""))
            text, rows, *rest = found
            note = rest[0] if rest else ""
            try:
                await self.call("editMessageText", chat_id=message["chat"]["id"], message_id=message["message_id"], text=text[:MOST_TEXT],
                                link_preview_options={"is_disabled": True}, reply_markup={"inline_keyboard": rows})
            except Trouble as e:
                if "not modified" not in e.why:
                    raise
        finally:
            with contextlib.suppress(Trouble):
                await self.call("answerCallbackQuery", callback_query_id=press["id"], **({"text": note[:190]} if note else {}))

    def do(self, who: str, data: str) -> tuple:
        """(what the message says now, its buttons, a short note)"""
        what, _, rest = data.partition(":")
        given = rest.split(":")
        gone = "This isn’t on your list any more.", []
        if what in ("s", "a"):
            doubt = next((d for d in whats_new.load(who)["doubts"] if str(d["id"]) == rest), None)
            return self.settled(who, "same" if what == "s" else "apart", doubt) if doubt else ("That question is settled already.", [])
        if not given[0].isdigit():
            return "This button doesn’t work any more.", []
        number = int(given[0])
        task = next((t for t in tasks.load(who) if t["id"] == number), None)
        if not task:
            return gone
        if what in ("y", "n"):
            if task["state"] in tasks.CLOSED or task["due"] != given[-1]:
                return *card(task), "It had changed. This is how it is now."
            return self.settled(who, "arrived" if what == "y" else "not yet", {"arrival": number, "due": task["due"]})
        if what in ("m", "b"):
            tasks.told(who, {number: task["news"]}, PLACE)
            return card(task, more=what == "m")
        action = {"d": "done", "x": "dropped", "u": "later", "o": "back", "l": "ask"}.get(what)
        if not action or len(given) < 2 or not given[1].isdigit() or int(given[1]) != task["rev"]:
            return *card(task), "It had changed. This is how it is now."
        if action == "ask":
            return card(task)[0], later_row(number, task["rev"])
        if action == "back":
            action = task["before_later"] or "open"
        until = {"until": given[2]} if action == "later" else {}
        if until and until["until"] <= str(date.today()):
            return card(task)[0], later_row(number, task["rev"]), "That day has passed. Pick another one."
        try:
            return card(tasks.change(who, number, action, "telegram", task["rev"], **until))
        except tasks.Changed as e:
            return (*card(e.now), "It had just changed. This is how it is now.") if e.now else gone

    @staticmethod
    def settled(who: str, how: str, about: dict) -> tuple:
        said = whats_new.settle(who, how, about, "telegram")
        following = whats_new.open_question(who)  # it goes on with the next delivery
        return said, for_question(following) if following else []

    # ---- messages that it starts itself ----

    async def send_news(self):
        while True:
            await asyncio.sleep(CHECK_S)
            for key in [k for k in self.state["links"] if k in self.people() and k not in self.silent and not (self.phone and self.phone.reaches(k)) and time.monotonic() >= self.later.get(k, (0, 0))[0]]:
                try:
                    await self.tell(key)
                    self.later.pop(key, None)
                except Trouble as e:
                    failed = self.later.get(key, (0, 0))[1] + 1
                    self.later[key] = (time.monotonic() + min(3600, CHECK_S * 2 ** failed), failed)
                    log.warning("a message couldn't be sent: %s", e)
                except (tasks.Refused, whats_new.Unreadable):
                    pass  # the Tasks page shows what is wrong
                except Exception:
                    log.exception("the messages for Telegram couldn't be sent")

    async def tell(self, key: str, now: datetime | None = None):
        """What a look found worth a message, once each, and at most one question at a time. Only between the hours in the settings."""
        now = now or datetime.now()
        first, last = home_settings.ASSISTANT["message_window"]
        if not self.state["token"] or not first <= f"{now:%H:%M}" <= last:
            return
        since, today = self.state["links"][key]["since"], now.date()
        state = await asyncio.to_thread(whats_new.load, key)
        waiting = [m for m in state["messages"] if not m.get("sent") and m["at"] >= since and m["at"][:10] == str(today)]
        items = {t["id"]: t for t in await asyncio.to_thread(tasks.load, key)}
        fresh = [m for m in waiting if m["task"] is None or self.counts(items.get(m["task"]), m)]
        details = self.state["details"]
        if fresh and not details:
            if not await self.send_once(key, f"{'One thing needs' if len(fresh) == 1 else f'{len(fresh)} things need'} you.", [[button("Show me", "w")]]):
                return
        for m in waiting:
            if m in fresh and details:
                text, rows = card(items[m["task"]]) if m["task"] is not None else (m["text"], [])
                if not await self.send_once(key, text, rows):
                    return
                await asyncio.to_thread(self.mark, key, m)  # at once, so that nothing that goes wrong from here sends it again
                await asyncio.to_thread(whats_new.told, key, {"tasks": {m["task"]: items[m["task"]]["news"]} if rows else {}, "news": [int(m["reason"][5:])] if m["task"] is None else [], "notes": False}, PLACE)
            await asyncio.to_thread(self.mark, key, m)
        if not details or not state["began"] or time.monotonic() - self.asked.get(key, -QUESTION_GAP_S) < QUESTION_GAP_S or whats_new.open_question(key):
            return  # one question at a time, and not while one is being answered at home
        active = tasks.in_order([t for t in items.values() if t["state"] in tasks.ACTIVE])
        if doubt := whats_new.next_doubt(state, active, today):
            text, asked, heard = doubt["text"], {"id": doubt["id"]}, {"doubt": doubt["id"]}
        elif late := whats_new.next_arrival(state, active, today):
            text, asked, heard = whats_new.arrival_question(late, today), {"arrival": late["id"], "due": late["due"]}, {"arrival": late["id"], "tasks": {late["id"]: late["news"]}}
        else:
            return
        if await self.send_once(key, text, for_question(asked)):
            self.asked[key], self.shown[key] = time.monotonic(), time.time()
            await asyncio.to_thread(whats_new.told, key, {"tasks": {}, "news": [], "notes": False, **heard}, PLACE)


# ---- the Settings page ----

def _on(request: Request) -> Telegram:
    if not (found := getattr(request.app.state, "telegram", None)):
        raise HTTPException(404, "Telegram isn't possible here.")
    return found


def shown(telegram: Telegram) -> dict:
    """Never the token."""
    links = telegram.state["links"]
    return {"bot": telegram.state["bot"] if telegram.state["token"] else "", "trouble": telegram.trouble, "details": telegram.state["details"],
            "people": [{"key": k, "name": name or "Everyone at home", "linked": links[k]["name"] if k in links else None, "blocked": k in telegram.silent} for k, name in sorted(telegram.people().items())]}


@router.get("/api/telegram")
async def see(request: Request):
    return shown(_on(request))


@router.put("/api/telegram")
async def change(request: Request):
    """token: connect a bot. details: whether messages say what they are about."""
    telegram, given = _on(request), await body_of(request)
    try:
        if isinstance(token := given.get("token"), str):
            if wrong := await telegram.connect(token.strip()):
                return refuse(wrong)
        elif isinstance(given.get("details"), bool):
            telegram.state["details"] = given["details"]
            telegram.save()
        else:
            return refuse("the page sent something that isn't possible. Reload it.", 400)
    except (OSError, tasks.Refused):
        return refuse("the connection couldn't be saved.", 500)
    return shown(telegram)


@router.post("/api/telegram/{what}")
async def about(what: str, request: Request):
    """link: an address for one person, with a code that works once. unlink: this person's chat. off: forget the bot and all links."""
    telegram, given = _on(request), await body_of(request)
    try:
        if what == "off":
            telegram.disconnect()
            return shown(telegram)
        if (key := given.get("who")) not in telegram.people():
            return refuse("there is no such person.", 404)
        if what == "unlink":
            telegram.state["links"].pop(key, None)
            telegram.save()
            return shown(telegram)
        if what == "link" and telegram.state["token"]:
            address = telegram.code_for(key)
            return {"address": address, "minutes": CODE_S // 60, "squares": ["".join("1" if x else "0" for x in row) for row in qr.make(address)]}
    except (OSError, tasks.Refused):
        return refuse("the connection couldn't be saved.", 500)
    raise HTTPException(404, "There is no such thing.")
