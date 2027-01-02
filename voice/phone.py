"""The phone app: tasks, the questions that only you can answer, and the chat, on a page that goes on the Home Screen of a phone.

It is a small server of its own inside this one, on another port. So settings, routines, the activity log and accounts can't be reached from it at all.

    who        listens on this PC only. Tailscale brings the requests of your own devices, over an encrypted connection, and adds who is signed in there
               (it takes out a made-up name). That sign-in has to be linked with a code from the Settings page, once, within ten minutes
    alerts     go through the phone's own push service (push.py), which can't read them. They only say that something needs you, unless you choose otherwise
    the chat   is in memory only, because an answer can be about email. Reminders and other things nobody has seen yet are kept, encrypted
    told       something counts as told when it was on the screen, and not already when an alert was sent
"""

import asyncio
import contextlib
import hashlib
import io
import json
import logging
import re
import secrets
import socket
import subprocess
import threading
import time
import wave
from datetime import date, datetime
from pathlib import Path

import numpy as np
import uvicorn
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.datastructures import MutableHeaders

import home_agent
import home_settings
import mailing
import passkey
import push
import qr
import sending
import speech
import tasks
import tasks_page
import timers
import watches
import whats_new
from admin import body_of, refuse
from away import MOST_TEXT, QUESTION_GAP_S, STALE_S, TOO_LONG, Away
from windows_crypt import protect, unprotect

PORT = 8095
WEB = Path(__file__).resolve().parent / "web-phone"
FILES = {"": "index.html", **{n: n for n in ("app.js", "sw.js", "style.css", "mic.js", "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png")}}
CODE_S = 600
ALLOW_S = 900  # for Google's own page
WAIT_S = 25  # how long a request for news about the chat is held open
CHECK_S = 30
MOST_KEPT = 60  # messages in the chat
MOST_PHONES = 5
VOICE_S = 60
VOICE_BYTES = VOICE_S * 32_000 + 32_000
UNSEEN_S = 4  # an answer that nobody has looked at for so long is worth an alert
HERE_S = 8  # the app was open just now
FOLLOW_S = 0.5  # how often it asks what became of an email
MISSING_S, SILENT_S = 10, 120  # how long until an email counts as lost: the sending program answers but doesn't know it, or doesn't answer
KEEP_ALERT_S = 12 * 3600  # for a phone that is off
TAILSCALE = Path(r"C:\Program Files\Tailscale\tailscale.exe")
RETRY_S = 30  # when the port is taken
ASK_TAILSCALE_S = 15  # not more often than this

ADD_PASSKEY = {"what": "Set up Face ID for emails"}
WRITING = "working"

log = logging.getLogger("voice.phone")
router = APIRouter()  # for the Settings page, on the main server
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)  # for the phones, on its own port


class Chat:
    """What one person sees in the chat."""

    def __init__(self):
        self.messages, self.version, self.next, self.changed = [], 0, 1, asyncio.Event()

    def _new(self, message):
        self.version += 1
        message["version"] = self.version
        self.changed.set()
        self.changed = asyncio.Event()

    def add(self, by: str, text: str, **more) -> dict:
        """by: "you", "it" or "alert"."""
        message = {"id": self.next, "by": by, "text": text, "at": datetime.now().isoformat(timespec="seconds"), "state": "done", "seen": by == "you", **more}
        self.next += 1
        self.messages.append(message)
        while len(self.messages) > MOST_KEPT:
            self.messages.remove(next((m for m in self.messages if m["seen"]), self.messages[0]))
        self._new(message)
        return message

    def change(self, message: dict, **more):
        message.update(more)
        self._new(message)


def for_page(message: dict) -> dict:
    return {k: message[k] for k in ("id", "by", "text", "at", "state", "version")} | {"yours": message.get("yours", ""), "tasks": message.get("tasks", []), "drafts": message.get("drafts", [])}


def ask_tailscale(*words) -> dict:
    found = subprocess.run([str(TAILSCALE), *words, "--json"], capture_output=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(found.stdout or b"{}")


def tailscale_now(ask=ask_tailscale, before="") -> tuple[dict, str]:
    """Whether Tailscale is there and shares the app, and the app's name on the network. before: what that name was."""
    found = {"installed": TAILSCALE.exists() or ask is not ask_tailscale, "on": False, "shared": False, "public": False, "other": False}
    if not found["installed"]:
        return found, ""
    try:
        status, serving = ask("status"), ask("serve", "status")
        name = str((status.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
        found["on"] = status.get("BackendState") == "Running"
        ways = (serving.get("Web") or {}).get(f"{name}:443", {}).get("Handlers") or {}
        found["shared"] = str((ways.get("/") or {}).get("Proxy", "")).rstrip("/") in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}")
        found["other"] = bool(ways) and not found["shared"]  # something of their own is at this address
        found["public"] = bool((serving.get("AllowFunnel") or {}).get(f"{name}:443"))
        return found, name if name.endswith(".ts.net") else ""
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        log.warning("Tailscale didn't answer")
        return found, before  # it may only be busy


class Phone(Away):
    place = "Phone"

    def __init__(self, engines, ask=ask_tailscale, send=push.send):
        super().__init__(engines)
        self._ask, self._send = ask, send
        # links: whose list -> {login, name, since, phones}. pushed: which questions an alert was sent for. kept: alerts nobody has seen
        self.state = {"key": "", "details": False, "links": {}, "pushed": {}, "kept": {}}
        self.trouble, self.codes, self.chats, self.boot = "", {}, {}, secrets.token_hex(4)
        self.address, self.sharing, self._asked_tailscale = "", {"installed": False, "on": False, "shared": False, "public": False}, 0.0
        self.here = {}  # whose -> when the app was open last
        self.asked, self.later = {}, {}  # as in telegram.py
        self.soon, self.saving = set(), asyncio.Lock()
        self.mailing, self.once, self.writing = getattr(engines, "mailing", None), {}, {}  # once: (whose, which email) -> (a number for one approval, the version, until when)
        self.following, self.ended, self.allowing = set(), {}, {}  # emails on their way, what became of the last ones, and who is at Google to allow sending
        self.adding_until = {}  # whose -> until when another phone may set up Face ID
        if self.mailing:
            self.mailing.phone = self
        self.added, self.adding = {}, asyncio.Lock()  # the phone's own number for a new task -> the task, so that a second try doesn't add it twice
        self.load()

    # ---- what is kept, encrypted for this Windows user ----

    @staticmethod
    def file():
        return home_agent.DATA / "phone.bin"

    def load(self):
        try:
            if self.file().exists():
                self.state |= json.loads(unprotect(self.file().read_bytes()))
        except (OSError, ValueError):
            log.error("the phone app's links can't be read")
            self.trouble = "The saved links can’t be read. Link the phones again."
        for key, kept in self.state["kept"].items():
            for m in kept:
                self.chat(key).add("alert", m["text"], at=m["at"])

    async def save(self):
        """One at a time, and written beside the event loop, because the Echos' sound runs there."""
        async with self.saving:
            self.state["kept"] = {key: [{"text": m["text"], "at": m["at"]} for m in chat.messages if m["by"] == "alert" and not m["seen"]]
                                  for key, chat in self.chats.items() if key in self.state["links"]}
            content = json.dumps(self.state).encode()
            await asyncio.to_thread(lambda: tasks._swap(self.file(), protect(content)))

    def chat(self, key: str) -> Chat:
        return self.chats.setdefault(key, Chat())

    # ---- Tailscale ----

    def look(self, again=False):
        """What Tailscale says about this PC's name and what it shares. Slow, so not on the event loop."""
        if not again and time.monotonic() - self._asked_tailscale < ASK_TAILSCALE_S:
            return
        self._asked_tailscale = time.monotonic()
        self.sharing, self.address = tailscale_now(self._ask, self.address)

    # ---- who ----

    def whose(self, login: str) -> str | None:
        people = self.people()
        return next((key for key, link in self.state["links"].items() if login and link["login"] == login and key in people), None)

    def reaches(self, key: str) -> bool:
        return key in self.people() and bool(self.state["links"].get(key, {}).get("phones"))

    def code_for(self, key: str) -> str:
        """The address that links whoever opens it. The code is behind the #, so it isn't in any log."""
        code = secrets.token_urlsafe(12)
        self.codes = {c: k for c, k in self.codes.items() if k[0] != key} | {code: (key, time.monotonic() + CODE_S)}
        return f"https://{self.address}/#link={code}"

    async def link(self, code: str, login: str, name: str) -> str | None:
        key, end = self.codes.pop(code, (None, 0))
        if not key or time.monotonic() > end or key not in self.people() or not login:
            return None
        old = self.state["links"].get(key)
        self.state["links"] = {k: x for k, x in self.state["links"].items() if x["login"] != login and k != key}  # one sign-in has one list
        self.state["links"][key] = old if old and old["login"] == login else {"login": login, "name": name[:60], "since": datetime.now().isoformat(timespec="seconds"), "phones": []}
        if not old or old["login"] != login:
            self.chats.pop(key, None)  # it was somebody else's
        self.adding_until[key] = time.monotonic() + CODE_S
        await self.save()
        return key

    async def unlink(self, key: str):
        self.state["links"].pop(key, None)
        self.state["pushed"].pop(key, None)
        self.stop_for(key)
        if chat := self.chats.pop(key, None):
            chat.changed.set()
        await self.save()

    # ---- emails to approve ----

    def may_add(self, key: str) -> bool:
        """Whether a phone may set up Face ID now: the first one, or one that was linked with a code just now. Otherwise whoever has the phone could add their own."""
        return not self.state["links"][key].get("passkeys") or time.monotonic() < self.adding_until.get(key, 0)

    async def tell_draft(self, key: str, number: int, version: int):
        """Once they aren't looking at the app any more, unless they have seen it there."""
        while time.monotonic() - self.here.get(key, -HERE_S) < HERE_S:
            await asyncio.sleep(1)
            if self.once.get((key, number), ("", 0, 0))[1] == version:
                return  # they have it open
        with contextlib.suppress(mailing.Refused, push.Trouble):
            draft = await asyncio.to_thread(mailing.find, key, number, version)
            await self.alert(key, "An email is waiting for your approval.", f"Email to {draft['name'] or draft['to'][0]}: {draft['subject']}", f"/#draft={number}", f"draft{number}")

    async def follow(self, key: str, number: int, going: str):
        """Until the sending program says what became of it."""
        if going in self.following:
            return
        self.following.add(going)
        try:
            missing = silent = None  # since when
            while True:
                try:
                    found, silent = (await asyncio.to_thread(sending.ask, "state", id=going))["state"], None
                except mailing.Refused:
                    found, silent = "", silent or time.monotonic()
                missing = missing or time.monotonic() if found == "missing" else None
                if silent and time.monotonic() - silent > SILENT_S:
                    found = "unclear"
                elif missing and time.monotonic() - missing < MISSING_S:
                    found = ""
                if found == "sent" or found in sending.BECAME:
                    break
                await asyncio.sleep(FOLLOW_S)
            self.ended = dict([*self.ended.items(), (going, found)][-50:])
            draft = await asyncio.to_thread(mailing.settle, key, number, going, found, sending.BECAME.get(found, ""))
            if draft and found == "sent":
                self.chat(key).add("it", f"Sent to {draft['name'] or draft['to'][0]}: {draft['subject']}", seen=True)
            if found != "sent":  # also if the app was open just now: they may have put the phone away
                with contextlib.suppress(push.Trouble):
                    await self.alert(key, "It isn’t clear whether an email was sent." if found in ("unclear", "missing") else "An email wasn’t sent.", sending.BECAME[found], f"/#draft={number}", f"draft{number}")
        except (mailing.Refused, tasks.Refused, OSError) as e:
            log.warning("it isn't known yet what became of email %d: %s", number, type(e).__name__)  # tidy() tries again
        finally:
            self.following.discard(going)

    async def rewrite(self, key: str, number: int, version: int, words: str):
        """After a comment. The model does one thing at a time."""
        trouble = ""
        try:
            async with self.engines.agent_lock:
                self.engines.make_room()
                made = await self.mailing.comment(key, number, version, words)
            self.later_on(self.tell_draft(key, number, made["version"]))
        except (mailing.Refused, tasks.Refused) as e:
            trouble = str(e)
        except Exception as e:
            log.warning("a new version of an email couldn't be written: %s", type(e).__name__)
            trouble = "I couldn’t write a new version. Please try again."
        finally:
            self.writing.pop((key, number), None)
            if trouble:
                self.writing[key, number] = trouble

    def edited(self, key: str, number: int, version: int, given: dict):
        """What they changed themselves. An answer always goes back to where the email came from."""
        draft = mailing.find(key, number, version)
        text, subject = mailing.clean(given.get("text"), mailing.MOST_TEXT), mailing.clean(given.get("subject"), mailing.MOST_SUBJECT, lines=False)
        to, known = draft["to"][0] if draft["reply"] else mailing.address_in(str(given.get("to") or "")), draft["known"]
        if not text or not subject:
            raise mailing.Refused("An email needs a subject and some text.")
        if not to:
            raise mailing.Refused("That isn’t an email address.")
        if to not in draft["to"]:
            known = {to: self.mailing.known(key, to)}
        self.writing.pop((key, number), None)
        mailing.new_version(key, number, version, "you", text=text, subject=subject, to=[to], known=known, typed=mailing.typed(draft, subject, text), **({} if to in draft["to"] else {"name": "", "called": ""}))

    # ---- alerts ----

    async def alert(self, key: str, text: str, detail="", url="/", tag="") -> bool:
        """On all of this person's phones. text says nothing about what it is; detail does, and is used if they chose that. Raises push.Trouble if no phone took it."""
        if not self.state["key"]:
            self.state["key"] = push.new_key()
            await self.save()
        key_pair, phones, went, wrong = push.load_key(self.state["key"]), list(self.state["links"].get(key, {}).get("phones", [])), False, None
        body = (detail if self.state["details"] and detail else text)[:300]
        content = json.dumps({"title": "Assistant", "body": body, "url": url, "tag": tag or secrets.token_hex(4)}).encode()

        async def one(phone):
            nonlocal went, wrong
            try:
                await self._send(phone, content, key_pair, KEEP_ALERT_S)
                went = True
            except push.Trouble as e:
                log.warning("an alert couldn't be sent: %s", e)
                if e.maybe:
                    went = True  # it may have arrived, so it isn't sent twice
                elif e.gone:
                    link = self.state["links"].get(key)
                    if link:
                        link["phones"] = [p for p in link["phones"] if p["endpoint"] != phone["endpoint"]]
                        await self.save()
                else:
                    wrong = e
        await asyncio.gather(*(one(p) for p in phones))
        if wrong and not went:
            raise wrong
        return went

    async def alert_for(self, for_s, *given, **more) -> bool:
        """The same, and without a connection it goes on trying for a while."""
        end, pause = time.monotonic() + for_s, 5
        while True:
            try:
                return await self.alert(*given, **more)
            except push.Trouble as e:
                if not e.again or time.monotonic() + pause > end:
                    return False
            await asyncio.sleep(pause)
            pause = min(60, pause * 2)

    async def send_to(self, person: str | None, text: str, for_s=0, item: dict | None = None) -> bool:
        """It is always in the chat. For a timer the alert has to go out too: without that it is said at home."""
        key = self.key_for(person, self.state["links"])
        if not key or not text.strip():
            return False
        said = {"timer": "Your timer is done.", "reminder": "You have a reminder."}.get((item or {}).get("kind"), "Something is ready for you.")
        message = self.chat(key).add("alert", text.strip())
        await self.save()
        if not item and time.monotonic() - self.here.get(key, -HERE_S) < HERE_S:
            self.later_on(self.if_unseen(key, message, said))  # they are looking at it, or have just left
            return True
        went = await self.alert_for(for_s, key, said, text.strip(), "/#chat", f"m{message['id']}")
        return went or not item

    # ---- questions ----

    async def run(self):
        others = [asyncio.create_task(work) for work in (self.work(), self.send_news(), self.ring())]
        try:
            await self.serve()
            await asyncio.gather(*others)
        finally:
            for task in (*others, *self.soon):
                task.cancel()
            await asyncio.gather(*others, *self.soon, return_exceptions=True)

    async def serve(self):
        """The phones' own server. If its port is taken, the rest of the assistant goes on without it, and it tries again."""
        app.state.phone = self
        await asyncio.to_thread(self.look, True)
        taken = ""
        while True:
            door = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    door.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # so that no other program can listen there as well
                door.bind(("127.0.0.1", PORT))
                break
            except OSError:
                door.close()
                if not taken:
                    log.error("port %d is taken, so the phone app can't start yet", PORT)
                    self.trouble = taken = f"Another program is using port {PORT}, so the phone app can’t start. It tries again by itself."
            await asyncio.sleep(RETRY_S)
        if self.trouble == taken:
            self.trouble = ""
        server = _Server(uvicorn.Config(app, log_level="warning", lifespan="off", proxy_headers=False, server_header=False, timeout_graceful_shutdown=1))
        serving = asyncio.create_task(server.serve(sockets=[door]))
        try:
            await asyncio.shield(serving)
        except asyncio.CancelledError:  # the assistant is stopping: a phone may be waiting for news, for up to a second more
            server.should_exit = True
            await asyncio.wait([serving], timeout=5)
            raise
        finally:
            serving.cancel()
            door.close()

    async def work(self):
        while True:
            key, *given = await self.words.get()
            try:
                await self.answer(key, *given)
            except Exception:
                log.exception("a question from the phone app couldn't be answered")
                self.chat(key).change(given[0], state="done")
                self.chat(key).add("it", "Sorry, something went wrong.", state="failed")

    def ask(self, key: str, yours: str, text="", audio: np.ndarray | None = None) -> dict:
        """Put a question in the queue. yours: the phone's own number for it, so that sending it again after a lost connection doesn't ask twice."""
        chat = self.chat(key)
        if there := next((m for m in chat.messages if m.get("yours") == yours), None):
            return there
        if self.words.full():
            raise HTTPException(429, "I’m still busy with earlier messages. Please try again in a moment.")
        message = chat.add("you", text, state="waiting", yours=yours)
        self.words.put_nowait((key, message, audio, time.time()))
        return message

    def halt(self, key: str):
        for _, message, *_ in self.stop_for(key):
            self.chat(key).change(message, state="stopped")

    async def answer(self, key: str, message: dict, audio=None, came=None):
        chat = self.chat(key)
        if key not in self.people() or key not in self.state["links"]:
            return  # unlinked meanwhile
        stop = threading.Event()
        self.stop, self.running, reply, drawn = stop, key, None, 0.0
        try:
            if audio is not None:
                text = (await self.engines.transcribe(audio)).strip()
                if stop.is_set():
                    return chat.change(message, state="stopped")
                if not any(c.isalnum() for c in text):
                    chat.change(message, text="(voice message)", state="done")
                    chat.add("it", "I couldn’t understand that. Please try again.", state="failed")
                    return
                chat.change(message, text=text)
            chat.change(message, state="done")
            reply = chat.add("it", "", state="working")

            def saw(so_far):
                nonlocal drawn
                if time.monotonic() - drawn > 0.25:  # not for every word
                    drawn = time.monotonic()
                    chat.change(reply, text=so_far.strip())
            if self.mailing:  # what was written at home isn't from this answer
                self.mailing.made = [m for m in self.mailing.made if m[0] != key]
            how, said = await self.think(key, message["text"], came, came, stop, saw)
        except Exception:
            if reply:
                chat.change(reply, text="Sorry, something went wrong.", state="failed")
                self.forget(key)
                log.exception("a question from the phone app couldn't be answered")
                return
            raise
        finally:
            self.running = None
        said = re.sub(r"[ \t]+", " ", said).strip()
        if how != "said":
            words = {"late": TOO_LONG, "stale": f"I couldn’t get to this within {STALE_S // 60} minutes, so I haven’t done anything. Send it again if you still want it."}.get(how, said or "Stopped.")
            return chat.change(reply, text=words, state="failed" if how != "stopped" else "stopped")
        # What it was about counts as told once it was on the screen (seen).
        heard, drafts = self.engines.heard.pop(self.place, []), []
        if self.mailing:
            drafts = list(dict.fromkeys(n for who, n in self.mailing.made if who == key))[-3:]
            self.mailing.made = [m for m in self.mailing.made if m[0] != key]
        chat.change(reply, text=said[:4 * MOST_TEXT] or "Done.", state="done", heard=heard, drafts=drafts, tasks=[n for who, what in heard if who == key for n in what.get("tasks", {})][:8])
        self.engines.replied(self.place)
        self.shown[key] = time.time()
        self.later_on(self.if_unseen(key, reply))

    def later_on(self, work):
        task = asyncio.create_task(work)
        self.soon.add(task)
        task.add_done_callback(self.soon.discard)

    async def if_unseen(self, key: str, message: dict, said="Your answer is ready."):
        await asyncio.sleep(UNSEEN_S)
        if not message["seen"]:
            with contextlib.suppress(push.Trouble):
                await self.alert(key, said, message["text"], "/#chat", f"m{message['id']}")

    async def seen(self, key: str, up_to: int):
        """Everything in the chat up to this message was on the screen."""
        fresh = [m for m in self.chat(key).messages if m["id"] <= up_to and not m["seen"] and m["state"] not in ("working", "waiting")]
        heard, newest = [], next((m for m in reversed(self.chat(key).messages) if m["by"] == "it"), None)
        for m in fresh:
            m["seen"] = True
            # a yes is about the end of the newest answer. The questions of older ones are still on the first screen
            heard += [(who, what if m is newest else {k: v for k, v in what.items() if k not in ("doubt", "arrival")}) for who, what in m.pop("heard", [])]
        if any(m["by"] == "alert" for m in fresh):
            await self.save()
        for who, what in heard:
            try:
                await asyncio.to_thread(whats_new.told, who, what, self.place)
            except (tasks.Refused, whats_new.Unreadable, OSError):
                log.exception("what was told couldn't be written down")

    # ---- what it starts itself ----

    async def tidy(self):
        """Emails that nobody answered are deleted after a day, also if nothing else happens."""
        for key in list(self.state["links"]):
            with contextlib.suppress(mailing.Refused, tasks.Refused, OSError):
                await asyncio.to_thread(mailing.tidy, key)
                for d in await asyncio.to_thread(mailing.load, key):
                    if d.get("going"):
                        self.later_on(self.follow(key, d["id"], d["going"]))

    async def send_news(self):
        while True:
            await asyncio.sleep(CHECK_S)
            await self.tidy()
            for key in [k for k in self.state["links"] if self.reaches(k) and time.monotonic() >= self.later.get(k, (0, 0))[0]]:
                try:
                    await self.tell(key)
                    self.later.pop(key, None)
                except push.Trouble:
                    failed = self.later.get(key, (0, 0))[1] + 1
                    self.later[key] = (time.monotonic() + min(3600, CHECK_S * 2 ** failed), failed)
                except (tasks.Refused, whats_new.Unreadable):
                    pass  # the Tasks page shows what is wrong
                except Exception:
                    log.exception("the alerts for the phone app couldn't be sent")

    async def tell(self, key: str, now: datetime | None = None):
        """An alert for what a look found, once each, and for a question at most once an hour. Only between the hours in the settings.
        It doesn't count as told or asked: the app shows it until they have seen or answered it, and an Echo still can."""
        now = now or datetime.now()
        first, last = home_settings.ASSISTANT["message_window"]
        if not first <= f"{now:%H:%M}" <= last:
            return
        if time.monotonic() - self.here.get(key, -HERE_S) < HERE_S:
            return  # they are looking at it
        since, today = self.state["links"][key]["since"], now.date()
        state = await asyncio.to_thread(whats_new.load, key)
        waiting = [m for m in state["messages"] if m["at"] >= since and whats_new.still_to_send(state, m, today)]
        items = {t["id"]: t for t in await asyncio.to_thread(tasks.load, key)}
        fresh = [m for m in waiting if m["task"] is None or self.counts(items.get(m["task"]), m)]
        if fresh:
            task = items.get(fresh[0]["task"]) if len(fresh) == 1 else None
            detail = f"{task['title']}. {task['now']}" if task else fresh[0]["text"] if len(fresh) == 1 else f"{len(fresh)} things: " + ", ".join(items[m["task"]]["title"] if m["task"] is not None else m["text"] for m in fresh)
            if not await self.alert(key, self.in_short(fresh), detail, f"/#task={task['id']}" if task else "/", "news"):
                return
        for m in waiting:
            await asyncio.to_thread(self.mark, key, m)
        if fresh or not state["began"] or time.monotonic() - self.asked.get(key, -QUESTION_GAP_S) < QUESTION_GAP_S:
            return
        there = {f"d{q['id']}" if "id" in q else f"a{q['arrival']}:{q['due']}": q for q in await asyncio.to_thread(whats_new.questions, key, today)}
        before = [name for name in self.state["pushed"].get(key, []) if name in there]  # after "not yet" it goes away for some days, and may then alert again
        if before != self.state["pushed"].get(key, []):
            self.state["pushed"][key] = before
            await self.save()
        for name, q in there.items():
            if name not in before:
                if await self.alert(key, "One question for you.", q["text"], "/", "question"):
                    self.asked[key] = time.monotonic()
                    self.state["pushed"][key] = [*before, name]
                    await self.save()
                return

    # ---- what the app shows ----

    def home(self, key: str) -> dict:
        """The first screen."""
        found = {"trouble": "", "questions": [], "news": [], "tasks": [], "finished": [], "drafts": [], "watches": []}
        if self.mailing:
            with contextlib.suppress(mailing.Refused):
                found["drafts"] = [{k: d[k] for k in ("id", "version", "to", "name", "subject")} | {"going": bool(d.get("going"))} for d in mailing.load(key)]
        try:
            state = whats_new.load(key)
            found["news"] = [{"id": n["id"], "sender": n["sender"], "text": whats_new.spoken(n["text"], date.today())} for n in state["news"]
                             if not n["told"] and (n.get("kind") == "watch" or not whats_new.ignores(state, n["sender"], n["address"], n["text"]))][:20]
            found["questions"] = whats_new.questions(key)[:10]
            found["trouble"] = state["trouble"] and whats_new.in_words(state, date.today()) or ""
        except whats_new.Unreadable:
            found["trouble"] = "I couldn’t read my notes about your email. The Tasks page on the PC can start them over."
        found["watches"] = tasks_page._watches(key)
        items = tasks.in_order(tasks.load(key))
        found["tasks"] = [self.shown_task(t) for t in items if t["state"] not in tasks.CLOSED]
        found["finished"] = [self.shown_task(t) for t in sorted((t for t in items if t["state"] in tasks.CLOSED), key=lambda t: t["closed"] or "", reverse=True)[:10]]
        return found

    @staticmethod
    def shown_task(task: dict) -> dict:
        return tasks_page.shown(task) | {"due_words": "" if task["state"] in tasks.CLOSED else tasks.due_words(task), "news": task["news"]}

    async def sound(self, key: str, number: int, part: int) -> bytes | None:
        """One piece of an answer, spoken, as a WAV file. None after the last one."""
        message = next((m for m in self.chat(key).messages if m["id"] == number and m["by"] != "you" and m["state"] == "done"), None)
        pieces = [words for piece in (speech.in_sentences(message["text"][:MOST_TEXT]) if message else ()) if (words := speech.speakable(piece).strip())]
        if not 0 <= part < len(pieces):
            return None
        spoken, stop = b"", threading.Event()
        try:
            async with asyncio.timeout(30):
                async for audio in self.engines.say(pieces[part], stop):
                    spoken += audio
        finally:
            stop.set()
        file = io.BytesIO()
        with wave.open(file, "wb") as out:
            out.setnchannels(1), out.setsampwidth(2), out.setframerate(self.engines.voice.rate)
            out.writeframes(spoken)
        return file.getvalue()


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # the main server handles Ctrl+C
        yield


# ---- the phones' server ----

def _phone(request: Request) -> Phone:
    return request.app.state.phone


def _key(request: Request) -> str:
    if not (key := _phone(request).whose(request.state.login)):
        raise HTTPException(403, "This sign-in isn’t linked to anyone yet.")
    return key


RULES = {
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; manifest-src 'self'; "
                               "worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
}


class Guard:
    """In front of everything. Not the simpler kind of middleware: with that, a request doesn't notice that the phone has gone."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def with_rules(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(RULES)
            await send(message)
        request = Request(scope)
        refused = await refusal(request)
        await (refused or self.app)(scope, receive, with_rules)


app.add_middleware(Guard)


async def refusal(request: Request) -> JSONResponse | None:
    """Only devices on the owner's own Tailscale network, at the right address. A change also has to come from the app's own page."""
    phone, host = _phone(request), request.headers.get("host", "").lower()
    if host != phone.address:
        await asyncio.to_thread(phone.look)  # Tailscale may have started after this did, or got another name
    login, refused = request.headers.get("tailscale-user-login", "").strip().lower(), None
    if not phone.address or host != phone.address or not login or "x-forwarded-for" not in request.headers:
        refused = JSONResponse({"error": "This can only be opened through Tailscale."}, 403)
    elif request.url.path.startswith("/api") and request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        refused = JSONResponse({"error": "Only the app's own page can use this."}, 403)
    elif request.method not in ("GET", "HEAD"):
        kind = request.headers.get("content-type", "").split(";")[0].strip()
        if request.headers.get("origin") != f"https://{host}":
            refused = JSONResponse({"error": "Only the app's own page can change something."}, 403)
        elif kind != ("application/octet-stream" if request.url.path == "/api/voice" else "application/json"):
            refused = JSONResponse({"error": "This kind of content isn't expected."}, 415)
    request.state.login = login
    return refused


@app.exception_handler(HTTPException)
async def plainly(request: Request, e: HTTPException):
    return JSONResponse({"error": e.detail}, e.status_code)


def _bad(what="The app sent something that isn’t possible. Close it and open it again."):
    return JSONResponse({"error": what}, 400)


@app.get("/api/me")
async def me(request: Request):
    """Who is linked, and what the app needs to ask for alerts."""
    phone, key = _phone(request), _phone(request).whose(request.state.login)
    if not key:
        return {"linked": False, "login": request.state.login}
    if not phone.state["key"]:
        phone.state["key"] = push.new_key()
        await phone.save()
    return {"linked": True, "login": request.state.login, "name": phone.people()[key] or "", "push": push.b64(push.point(push.load_key(phone.state["key"]))),
            "phones": len(phone.state["links"][key]["phones"]), "details": phone.state["details"], "face": bool(phone.mailing) and phone.may_add(key)}


@app.post("/api/link")
async def link(request: Request):
    code, name = (await body_of(request)).get("code"), request.headers.get("tailscale-user-name", "")
    if not isinstance(code, str) or not await _phone(request).link(code, request.state.login, name if name.isascii() and name.isprintable() and not name.startswith("=?") else request.state.login):
        return JSONResponse({"error": "This code doesn’t work any more. Make a new one on the Settings page on the PC."}, 410)
    return {"ok": True}


@app.get("/api/home")
async def home(request: Request):
    phone, key = _phone(request), _key(request)
    phone.here[key] = time.monotonic()
    try:
        return await asyncio.to_thread(phone.home, key)
    except tasks.Refused as e:
        return JSONResponse({"error": str(e) or "The task list can’t be read. The Tasks page on the PC can help."}, 503)


async def _do(work, *given, **more):
    try:
        return await asyncio.to_thread(work, *given, **more)
    except tasks.Changed:
        return JSONResponse({"error": "It had just changed. This is how it is now."}, 409)
    except (tasks.Refused, whats_new.Unreadable) as e:
        return JSONResponse({"error": str(e)[:1].upper() + str(e)[1:] or "That isn’t possible right now."}, 400)
    except OSError:
        return JSONResponse({"error": "It couldn’t be saved."}, 500)


@app.post("/api/tasks")
async def add(request: Request):
    key, given = _key(request), await body_of(request)
    phone, yours = _phone(request), (key, str(given.get("yours") or secrets.token_hex(8))[:40])
    async with phone.adding:
        if yours not in phone.added:
            done = await _do(tasks.add, key, given.get("title"), "", given.get("due") or None, "open", "phone")
            if isinstance(done, JSONResponse):
                return done
            phone.added = dict([*phone.added.items(), (yours, done["id"])][-100:])
    return {"ok": True, "id": phone.added[yours]}


@app.put("/api/tasks/{number}")
async def change(number: int, request: Request):
    """Only what the buttons can do, and only for the version that was on the screen."""
    key, given = _key(request), await body_of(request)
    action, more = given.get("action"), {}
    if action not in ("done", "dropped", "later", "back", "open", "waiting", "delete") or type(given.get("rev")) is not int:
        return _bad()
    if action == "later":
        more = {"until": given.get("until")}
    if action == "back":
        task = next((t for t in await asyncio.to_thread(tasks.load, key) if t["id"] == number), None)
        action = task and task["before_later"] or "open"
    done = await _do(tasks.change, key, number, action, "phone", given["rev"], **more)
    return done if isinstance(done, JSONResponse) else {"ok": True}


@app.post("/api/watches/{number}")
async def watch(number: int, request: Request):
    """A button of something that it keeps an eye on. Number 0 makes a new one."""
    key, given = _key(request), await body_of(request)
    action, url = given.get("action"), given.get("url") or ""
    if not isinstance(action, str) or not isinstance(url, str):
        return _bad()
    done = await _do(watches.start_over, key) if action == "start over" else await _do(watches.act, key, number, action, url) if number else await _do(watches.add, key, given.get("title"), 1, "phone")
    return done if isinstance(done, JSONResponse) else {"ok": True}


@app.post("/api/question")
async def question(request: Request):
    """The answer to one that is still open. It is looked up again, so that an old screen can't change anything."""
    key, given = _key(request), await body_of(request)
    if not isinstance(given.get("yes"), bool):
        return _bad()

    def settle():
        found = next((q for q in whats_new.questions(key) if all(q.get(k) == given.get(k) for k in ("id", "arrival", "due"))), None)
        if not found:
            return "That is settled already."
        how = ("same" if given["yes"] else "apart") if "id" in found else "arrived" if given["yes"] else "not yet"
        doubt = next((d for d in whats_new.load(key)["doubts"] if d["id"] == found["id"]), None) if "id" in found else found
        return whats_new.settle(key, how, doubt, "phone", follow=False)
    done = await _do(settle)
    return done if isinstance(done, JSONResponse) else {"ok": True, "said": done}


@app.post("/api/told")
async def told(request: Request):
    """They have read these: tasks: {number: its news then}, news: [numbers]."""
    key, given = _key(request), await body_of(request)
    items, news = given.get("tasks") or {}, given.get("news") or []
    if not isinstance(items, dict) or not isinstance(news, list) or not all(str(k).isdigit() and type(v) is int for k, v in items.items()) or not all(type(n) is int for n in news):
        return _bad()
    done = await _do(whats_new.told, key, {"tasks": {int(k): v for k, v in items.items()}, "news": news, "notes": False}, Phone.place)
    return done if isinstance(done, JSONResponse) else {"ok": True}


@app.get("/api/chat")
async def chat(request: Request, boot: str = "", since: int = 0):
    """What changed in the chat. Waits for a while if nothing did, so that an answer appears as it is made."""
    phone, key = _phone(request), _key(request)
    phone.here[key] = time.monotonic()
    found = phone.chat(key)
    if boot == phone.boot and found.version <= since:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(WAIT_S):
                while found.version <= since and phone.whose(request.state.login) == key and not await request.is_disconnected():
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(2):
                            await found.changed.wait()
                    phone.here[key] = time.monotonic()
    _key(request)  # it may have been unlinked meanwhile
    start = since if boot == phone.boot else 0
    return {"boot": phone.boot, "version": found.version, "first": found.messages[0]["id"] if found.messages else 0, "messages": [for_page(m) for m in found.messages if m["version"] > start]}


@app.post("/api/chat")
async def ask(request: Request):
    phone, key, given = _phone(request), _key(request), await body_of(request)
    text, yours = given.get("text"), given.get("yours")
    if not isinstance(text, str) or not (text := text.strip()) or not isinstance(yours, str) or not re.fullmatch(r"[\w-]{8,40}", yours):
        return _bad()
    return {"id": phone.ask(key, yours, text[:MOST_TEXT])["id"]}


@app.post("/api/voice")
async def voice(request: Request, yours: str = ""):
    """What they said, as 16,000 samples a second."""
    phone, key, content = _phone(request), _key(request), b""
    if not re.fullmatch(r"[\w-]{8,40}", yours):
        return _bad()
    async for part in request.stream():
        content += part
        if len(content) > VOICE_BYTES:
            return JSONResponse({"error": f"That was too long. A voice message can take {VOICE_S} seconds."}, 413)
    if len(content) < 8000:
        return _bad("That was too short to hear.")
    return {"id": phone.ask(key, yours, "", np.frombuffer(content[:len(content) // 2 * 2], "<i2").astype(np.float32) / 32768)["id"]}


@app.post("/api/stop")
async def stop(request: Request):
    phone, key = _phone(request), _key(request)
    await body_of(request)
    phone.halt(key)
    return {"ok": True}


@app.post("/api/seen")
async def seen(request: Request):
    phone, key, up_to = _phone(request), _key(request), (await body_of(request)).get("up_to")
    if type(up_to) is not int:
        return _bad()
    await phone.seen(key, up_to)
    return {"ok": True}


@app.get("/api/sound/{number}/{part}")
async def sound(number: int, part: int, request: Request):
    try:
        found = await _phone(request).sound(_key(request), number, part)
    except TimeoutError:
        return JSONResponse({"error": "The voice is busy."}, 503)
    return Response(found, media_type="audio/wav") if found else Response(status_code=204)


@app.post("/api/alerts")
async def alerts(request: Request):
    """on: this phone's push address. off: no more alerts on the phone with that address."""
    phone, key, given = _phone(request), _key(request), await body_of(request)
    link = phone.state["links"][key]
    try:
        if "on" in given:
            fresh = push.checked(given["on"]) | {"since": datetime.now().isoformat(timespec="seconds")}
            link["phones"] = [*(p for p in link["phones"] if p["endpoint"] != fresh["endpoint"]), fresh][-MOST_PHONES:]
        elif isinstance(given.get("off"), str):
            link["phones"] = [p for p in link["phones"] if p["endpoint"] != given["off"]]
        else:
            return _bad()
        await phone.save()
    except push.Refused as e:
        return _bad(str(e))
    except (OSError, tasks.Refused):
        return JSONResponse({"error": "It couldn’t be saved."}, 500)
    return {"ok": True}


# ---- emails that wait for an approval (mailing.py), and handing an approved one over (sending.py) ----

def _mail(request: Request) -> tuple:
    phone, key = _phone(request), _key(request)
    if not phone.mailing:
        raise HTTPException(404, "Emails aren’t possible here.")
    phone.here[key] = time.monotonic()
    return phone, key


async def _mailing(work, *given):
    try:
        return await asyncio.to_thread(work, *given)
    except mailing.Changed as e:
        return JSONResponse({"error": str(e), "changed": True}, 409)
    except (mailing.Refused, passkey.Refused, tasks.Refused) as e:
        return _bad(str(e))
    except OSError:
        return JSONResponse({"error": "It couldn’t be saved."}, 500)


@app.get("/api/passkey")
async def ready_for_passkey(request: Request):
    phone, key = _phone(request), _key(request)
    if not phone.may_add(key):
        return _bad("Face ID is set up already. For another phone, or to set it up again, press “Link a phone” on the Settings page on the PC and scan the code.")
    once = phone.once[key, "passkey"] = (secrets.token_urlsafe(24), 0, time.monotonic() + passkey.GOOD_FOR_S)
    user = hashlib.sha256(f"approve {key} {once[0]}".encode()).digest()[:16]  # a new one each time, so that it never takes the place of another phone's
    return {"challenge": push.b64(passkey.challenge(ADD_PASSKEY, once[0])), "user": push.b64(user)}


@app.post("/api/passkey")
async def add_passkey(request: Request):
    phone, key, given = _phone(request), _key(request), await body_of(request)
    once, _, end = phone.once.pop((key, "passkey"), ("", 0, 0))
    if not phone.may_add(key) or not once or time.monotonic() > end:
        return _bad("That took too long. Please try again.")
    try:
        fresh = passkey.new_phone(given, passkey.challenge(ADD_PASSKEY, once), f"https://{phone.address}")
    except passkey.Refused as e:
        return _bad(str(e))
    link = phone.state["links"][key]
    link["passkeys"] = [*link.get("passkeys", []), {**fresh, "since": datetime.now().isoformat(timespec="seconds")}][-MOST_PHONES:]
    phone.adding_until.pop(key, None)
    await phone.save()
    log.warning("Face ID was set up on a phone")
    return {"ok": True}


@app.get("/api/drafts/{number}")
async def draft(number: int, request: Request):
    """The saved email itself, and what the phone has to sign for it."""
    phone, key = _mail(request)
    found = await _mailing(mailing.find, key, number)
    if isinstance(found, JSONResponse):
        return found
    once = phone.once[key, number] = (secrets.token_urlsafe(24), found["version"], time.monotonic() + passkey.GOOD_FOR_S)
    reply, phones = found["reply"], [p["id"] for p in phone.state["links"][key].get("passkeys", [])]
    signs, (way, why) = push.b64(passkey.challenge(mailing.sealed(found), once[0])), await asyncio.to_thread(sending.way, key, found, phones) if not found.get("going") else ("", "")
    if found.get("going"):
        phone.later_on(phone.follow(key, number, found["going"]))
    elif way == "send":
        with contextlib.suppress(mailing.Refused):  # if it went away just now, approving says so
            signs = (await asyncio.to_thread(sending.ask, "prepare", who=key, draft=mailing.sealed(found)))["challenge"]
    return {**{k: found[k] for k in ("id", "version", "at", "account", "to", "name", "subject", "text", "by", "before")}, "said": found["said"][1:], "warnings": mailing.warnings(found), "working": phone.writing.get((key, number), ""),
            "reply": reply and {k: reply[k] for k in ("from", "subject", "at", "text")}, "challenge": signs, "passkeys": phones, "way": way, "why": why, "note": found.get("note", ""), "going": found.get("going", ""), "may_add": phone.may_add(key)}


@app.get("/api/going/{going}")
async def on_its_way(going: str, request: Request):
    """What became of an email that was approved: nothing yet, or the last word."""
    phone, key = _mail(request)
    there = phone.ended.get(going) or "" if any(d.get("going") == going for d in await asyncio.to_thread(mailing.load, key)) else phone.ended.get(going, "gone")
    return {"state": there}


@app.get("/allowed")
async def allowed(request: Request, state: str = "", code: str = ""):
    """Google sends them back here, after its own page where they allow sending. Only the sending program can use the answer."""
    phone, key = _phone(request), _key(request)
    whose, number, end = phone.allowing.pop(state, ("", 0, 0))
    if whose != key or time.monotonic() > end:
        return Response("That took too long, or it was opened twice. Go back to the app and tap Send it again.", 400, media_type="text/plain; charset=utf-8")
    note = "Sending is allowed now. Nothing was sent yet: check the email once more, and tap Send it."
    try:
        if not code:
            raise mailing.Refused("Google didn’t get your permission, so nothing was changed.")
        await asyncio.to_thread(sending.ask, "allowed", who=key, state=state, code=code)
        log.warning("sending was allowed at Google")
    except mailing.Refused as e:
        note = str(e)
    with contextlib.suppress(mailing.Refused, tasks.Refused, OSError):
        await asyncio.to_thread(mailing.remark, key, number, note)
    return Response(status_code=303, headers={"Location": f"/#draft={number}"})


@app.post("/api/drafts/{number}/{step}")
async def decide(number: int, step: str, request: Request):
    """approve, allow, decline, comment or edit. Only for the version that was on the screen."""
    (phone, key), given = _mail(request), await body_of(request)
    version = given.get("version")
    if type(version) is not int or step not in ("approve", "allow", "decline", "comment", "edit"):
        return _bad()
    if phone.writing.get((key, number)) == WRITING:
        return JSONResponse({"error": "A new version is being written.", "changed": True}, 409)
    if step == "allow":
        found = await _mailing(lambda: mailing.find(key, number, version) and sending.ask("allow", who=key))
        if isinstance(found, JSONResponse):
            return found
        phone.allowing = {k: v for k, v in phone.allowing.items() if v[2] > time.monotonic()} | {found["state"]: (key, number, time.monotonic() + ALLOW_S)}
        return {"url": found["url"]}
    if step == "approve" and given.get("way") == "send":  # the sending program checks the signature, not this one
        signed = {k: given.get(k) for k in ("id", "about", "client", "signature")}

        def give(approved, going):
            try:
                return sending.ask("approve", who=key, draft=approved, given=signed, id=going)["id"]
            except sending.Lost:  # it may have it. follow() finds out
                return going
        done = await _mailing(mailing.hand_over, key, number, version, give)
        if not isinstance(done, JSONResponse):
            phone.later_on(phone.follow(key, number, done))
            return {"going": done}
    elif step == "approve":  # a trial, but only if it still is one: this deletes the draft
        found = await _mailing(mailing.find, key, number, version)
        if isinstance(found, JSONResponse):
            return found
        way, why = await asyncio.to_thread(sending.way, key, found, [p["id"] for p in phone.state["links"][key].get("passkeys", [])])
        if way != "trial":
            return JSONResponse({"error": why or "This email can really be sent now. Check it again.", "changed": True}, 409)
        once, shown_then, end = phone.once.pop((key, number), ("", 0, 0))  # good for one try
        if not once or time.monotonic() > end or shown_then != version:
            return JSONResponse({"error": "It was open for too long. Check it again.", "changed": True}, 409)

        def check(approved):
            one = next((p for p in phone.state["links"].get(key, {}).get("passkeys", []) if p["id"] == given.get("id")), None)
            if not one:
                raise passkey.Refused("Face ID isn’t set up for this phone.")
            passkey.check(given, one, passkey.challenge(approved, once), f"https://{phone.address}")
        done = await _mailing(mailing.approve, key, number, version, check)
    elif step == "decline":
        done = await _mailing(mailing.decline, key, number, version)
    elif step == "edit":
        done = await _mailing(phone.edited, key, number, version, given)
    else:
        words = given.get("words")
        done = await _mailing(mailing.find, key, number, version)
        if not isinstance(words, str) or not words.strip():
            return _bad("Say what should be different.")
        if not isinstance(done, JSONResponse) and phone.writing.get((key, number)) != WRITING:
            phone.writing[key, number] = WRITING
            phone.later_on(phone.rewrite(key, number, version, words))
    return done if isinstance(done, JSONResponse) else {"ok": True}


@app.get("/{name}")
async def page(name: str = ""):
    if name not in FILES:
        raise HTTPException(404, "There is nothing here.")
    return FileResponse(WEB / FILES[name], media_type="application/manifest+json" if name.endswith(".webmanifest") else "text/javascript" if name.endswith(".js") else None)


app.add_api_route("/", page, methods=["GET"])


# ---- the Settings page, on the main server ----

def _on(request: Request) -> Phone:
    if not (found := getattr(request.app.state, "phone", None)):
        raise HTTPException(404, "The phone app isn't possible here.")
    return found


def shown(phone: Phone) -> dict:
    links = phone.state["links"]
    return {"address": f"https://{phone.address}" if phone.address else "", "port": PORT, **phone.sharing, "trouble": phone.trouble, "details": phone.state["details"],
            "people": [{"key": k, "name": name or "Everyone at home", "linked": links[k]["name"] if k in links else None, "phones": len(links[k]["phones"]) if k in links else 0}
                       for k, name in sorted(phone.people().items())]}


@router.get("/api/phone")
async def see(request: Request, again: bool = False):
    phone = _on(request)
    await asyncio.to_thread(phone.look, again)
    return shown(phone)


@router.put("/api/phone")
async def choose(request: Request):
    """details: whether alerts say what they are about."""
    phone, given = _on(request), await body_of(request)
    if not isinstance(given.get("details"), bool):
        return refuse("the page sent something that isn't possible. Reload it.", 400)
    phone.state["details"] = given["details"]
    try:
        await phone.save()
    except (OSError, tasks.Refused):
        return refuse("it couldn't be saved.", 500)
    return shown(phone)


@router.post("/api/phone/{what}")
async def about(what: str, request: Request):
    """link: an address for one person, with a code that works once. unlink: this person's sign-in and phones."""
    phone, key = _on(request), (await body_of(request)).get("who")
    if not isinstance(key, str) or key not in phone.people():
        return refuse("there is no such person.", 404)
    if what == "unlink":
        try:
            await phone.unlink(key)
        except (OSError, tasks.Refused):
            return refuse("it couldn't be saved.", 500)
        return shown(phone)
    if what == "link":
        await asyncio.to_thread(phone.look, True)
        if not (phone.sharing["on"] and phone.sharing["shared"] and phone.address):
            return refuse("Tailscale doesn't share the app yet. Follow the steps first.")
        address = phone.code_for(key)
        return {"address": address, "minutes": CODE_S // 60, "squares": ["".join("1" if x else "0" for x in row) for row in qr.make(address)]}
    raise HTTPException(404, "There is no such thing.")
