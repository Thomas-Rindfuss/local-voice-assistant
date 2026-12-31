"""The phone app, with a made-up phone and a made-up Tailscale: who gets in, the tasks and questions, the chat, and the alerts. Made-up data only, and nothing goes out.

    python tests/test_phone.py          run the tests
    python tests/test_phone.py --show   serve the app on http://localhost:8096 and the Settings page on http://localhost:8094, with made-up data
"""

import asyncio
import contextlib
import io
import json
import sys
import threading
import time
import wave
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import httpx
import jwt
import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import test_admin as t
from test_admin import FakeAgent, engines, report, server

import alerts
import away
import home_settings
import phone
import push
import tasks
import telegram
import timers
import whats_new
from history import key_of
from windows_crypt import unprotect

HOST, ME, OTHER = "assistant.made-up.ts.net", "alex@example.com", "sam@example.com"
TODAY = date.today()
NOON = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
who = next(iter(engines.who.known), None) if engines.who else None
who = key_of(who) if who else tasks.HOME


class Tailscale:
    """Stands in for the program on this PC."""

    def __init__(self):
        self.on, self.shared, self.public, self.port, self.asked = True, True, False, phone.PORT, 0

    def __call__(self, *words):
        self.asked += 1
        if words == ("status",):
            return {"BackendState": "Running" if self.on else "Stopped", "Self": {"DNSName": HOST + "."}}
        return {"Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{self.port}"}}}}, "AllowFunnel": {f"{HOST}:443": True} if self.public else None} if self.shared else {}


class Sender:
    """Stands in for the push services."""

    def __init__(self):
        self.sent, self.wrong = [], None

    async def __call__(self, sub, text, key, keep_s=0):
        if self.wrong:
            raise self.wrong
        self.sent.append((sub["endpoint"], json.loads(text)))

    def got(self):
        found, self.sent = self.sent, []
        return [m for _, m in found]


def a_phone(number=1):
    """What a phone's browser gives when alerts are allowed, and its secret keys."""
    key, secret = ec.generate_private_key(ec.SECP256R1()), bytes(range(16))
    return {"endpoint": f"https://web.push.apple.com/made-up-{number}", "keys": {"p256dh": push.b64(push.point(key)), "auth": push.b64(secret)}}, key, secret


class Pretend:
    """An agent that talks, slowly if asked to."""

    def __init__(self, *words, pause=0.0, stuck=False):
        self.words, self.pause, self.stuck, self.messages, self.asked, self.person = words, pause, stuck, [], [], None


def talk(agent):
    async def ask(text, stop, wake_word, place, agent_given):
        agent.asked.append((text, place, timers.chat, timers.here))
        for word in agent.words:
            if agent.pause:
                await asyncio.sleep(agent.pause)
            if stop.is_set():
                return
            yield {"data": word}
        while agent.stuck and not stop.is_set():
            await asyncio.sleep(0.01)
    return ask


def parcel(title, days=1, **more):
    """A delivery whose day has passed, as an email would make it."""
    made = tasks.add(who, title, due=str(TODAY - timedelta(days=days)), state="waiting", **more)["id"]
    items = tasks.load(who)
    next(x for x in items if x["id"] == made)["kind"] = "delivery"
    tasks._save(who, items)
    return made


def task(number):
    return next((x for x in tasks.load(who) if x["id"] == number), None)


async def until(ready, for_s=3.0):
    end = time.monotonic() + for_s
    while not ready() and time.monotonic() < end:
        await asyncio.sleep(0.01)
    return bool(ready())


def web(app=phone.app, login=ME, host=HOST, **headers):
    given = {"host": host, "x-forwarded-for": "100.64.0.1", "origin": f"https://{host}", "sec-fetch-site": "same-origin"} | ({"tailscale-user-login": login, "tailscale-user-name": "Alex"} if login else {})
    given = {k: v for k, v in (given | {k.replace("_", "-"): v for k, v in headers.items()}).items() if v is not None}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=f"https://{host}", headers=given)


# ---- the alerts themselves ----

def sealing():
    made = push.encrypt(b"When I grow up, I want to be a watermelon",
                        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg",
                        push.load_key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), push.raw("DGv6ra1nlYgDCS1FRnbzlw"))
    report("the example in RFC 8291 comes out the same", push.b64(made) == "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
           "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN", push.b64(made))
    sub, key, secret = a_phone()
    body = push.encrypt("Your timer is done. ✓".encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
    salt, point, sealed = body[:16], body[21:86], body[86:]
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point))
    first = HKDF(hashes.SHA256(), 32, secret, b"WebPush: info\0" + push.point(key) + point).derive(shared)
    opened = AESGCM(HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(first)).decrypt(HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(first), sealed, None)
    report("only the phone can open an alert", opened.rstrip(b"\0") == "Your timer is done. ✓".encode() + b"\x02" and b"timer" not in body, opened)
    mine = push.load_key(push.new_key())
    signed = push.headers(sub["endpoint"], mine, 60)
    token = next(part.split("=", 1)[1].rstrip(",") for part in signed["Authorization"].replace("vapid ", "").replace(",", ", ").split() if part.startswith("t="))
    claims = jwt.decode(token, mine.public_key(), algorithms=["ES256"], audience="https://web.push.apple.com")
    report("it is signed for the push service, without anybody's address", "example.com" in claims["sub"] and claims["exp"] < time.time() + 86400, claims)

    def refused(change):
        try:
            push.checked({**sub, **change})
            return False
        except push.Refused:
            return True
    wrong = ["http://web.push.apple.com/x", "https://push.apple.com.evil.example/x", "https://evil.example/x", "https://web.push.apple.com:8443/x", "https://user@web.push.apple.com/x", "https://127.0.0.1/x", "https://evilfcm.googleapis.com/x", "https://x.fcm.googleapis.com/x", 7, ""]
    report("only known push services are called", all(refused({"endpoint": e}) for e in wrong), [e for e in wrong if not refused({"endpoint": e})])
    report("also those of Android and Firefox", not refused({"endpoint": "https://fcm.googleapis.com/fcm/send/x"}) and not refused({"endpoint": "https://updates.push.services.mozilla.com/wpush/v2/x"}))
    report("and only with real keys", refused({"keys": {"p256dh": "AAAA", "auth": sub["keys"]["auth"]}}) and refused({"keys": None}))


async def delivery():
    sub, _, _ = a_phone()
    key, real = push.load_key(push.new_key()), httpx.AsyncClient

    async def went(answer):
        def handle(request):
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer)
        push.httpx.AsyncClient = lambda **more: real(transport=httpx.MockTransport(handle), **more)
        try:
            await push.send(sub, b"x", key)
            return "sent"
        except push.Trouble as e:
            return ("gone " if e.gone else "") + ("maybe " if e.maybe else "") + ("again" if e.again else "never")
        finally:
            push.httpx.AsyncClient = real
    found = [await went(a) for a in (201, 410, 404, 403, 429, 503, httpx.ConnectError("x"), httpx.ReadTimeout("x"))]
    report("what comes back from the push service is understood", found == ["sent", "gone never", "gone never", "never", "again", "maybe again", "again", "maybe again"], found)


# ---- who gets in ----

async def doors(one, scale):
    async with web(login=None) as c:
        report("nobody gets in without Tailscale's sign-in", (await c.get("/api/me")).status_code == 403 and (await c.get("/")).status_code == 403)
    async with web(host="localhost:8095") as c:
        report("nor at another address", (await c.get("/api/me")).status_code == 403)
    async with web(x_forwarded_for=None) as c:
        report("nor directly on this PC with a made-up sign-in", (await c.get("/api/me")).status_code == 403)
    async with web() as c:
        me = (await c.get("/api/me")).json()
        report("somebody new is told that they aren't linked", me == {"linked": False, "login": ME}, me)
        tried = [(await c.get(p)).status_code for p in ("/api/home", "/api/chat", "/api/sound/1/0")] + [(await c.post(p, json={})).status_code for p in ("/api/tasks", "/api/question", "/api/chat", "/api/told", "/api/seen", "/api/stop", "/api/alerts")]
        tried += [(await c.put("/api/tasks/1", json={})).status_code, (await c.post("/api/voice?yours=12345678", content=b"x", headers={"content-type": "application/octet-stream"})).status_code]
        report("and gets nothing", set(tried) == {403}, tried)
        code = one.code_for(who).split("#link=")[1]
        report("a made-up code doesn't link", (await c.post("/api/link", json={"code": "nope"})).status_code == 410 and (await c.post("/api/link", json={"code": 5})).status_code == 410)
        report("the right one does", (await c.post("/api/link", json={"code": code})).status_code == 200 and one.whose(ME) == who)
        report("once", (await c.post("/api/link", json={"code": code})).status_code == 410)
        code = one.code_for(who).split("#link=")[1]
        one.codes[code] = (who, time.monotonic() - 1)
        report("and not after ten minutes", (await c.post("/api/link", json={"code": code})).status_code == 410)
        me = await c.get("/api/me")
        report("the app gets its key for alerts, and not the secret one", len(push.raw(me.json()["push"])) == 65 and one.state["key"] not in me.text)
        report("settings, routines, logs and accounts aren't there", {(await c.get(p)).status_code for p in ("/api/settings", "/api/activity", "/api/routines", "/api/status", "/api/phone", "/docs", "/openapi.json", "/../phone.py", "/..%2fphone.py", "/server.py")} == {404})
        page = await c.get("/")
        report("the page comes with strict rules", page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"] and page.headers["cache-control"] == "no-store" and page.headers["x-frame-options"] == "DENY")
        report("all its files are there", {(await c.get("/" + n)).status_code for n in phone.FILES} == {200})
    async with web(login=OTHER) as c:
        report("somebody else on the network gets nothing", (await c.get("/api/home")).status_code == 403)
    async with web(origin="https://evil.example") as c:
        report("another website can't change anything", (await c.post("/api/tasks", json={"title": "x"})).status_code == 403)
    async with web(origin=None) as c:
        report("nor can a request without an origin", (await c.post("/api/tasks", json={"title": "x"})).status_code == 403)
    async with web(sec_fetch_site="cross-site") as c:
        report("nor read anything", (await c.get("/api/home")).status_code == 403)
    async with web() as c:
        report("only the expected kind of content is read", (await c.post("/api/tasks", content="title=x", headers={"content-type": "text/plain"})).status_code == 415)
        report("something that isn't an object is refused", (await c.post("/api/tasks", content="[1]", headers={"content-type": "application/json"})).status_code in (400, 413, 422))
    raw = one.file().read_bytes()
    report("what is kept is encrypted", ME.encode() not in raw and ME in unprotect(raw).decode() if isinstance(unprotect(raw), bytes) else ME in unprotect(raw))
    again = phone.Phone(engines, scale, Sender())
    report("and is still there after a restart", again.whose(ME) == who)
    asked = scale.asked
    async with web(host="evil.example") as c:
        for _ in range(5):
            await c.get("/")
    report("a wrong address doesn't keep asking Tailscale", scale.asked - asked <= 2, scale.asked - asked)


# ---- tasks and questions ----

async def lists(one):
    async with web() as c:
        async def home():
            return (await c.get("/api/home")).json()
        made = (await c.post("/api/tasks", json={"title": "Buy milk"})).json()["id"]
        shown = await home()
        mine = next(x for x in shown["tasks"] if x["id"] == made)
        report("a task can be added", mine["title"] == "Buy milk" and task(made)["history"][0]["by"] == "phone", task(made))
        twice = [(await c.post("/api/tasks", json={"title": "Buy eggs", "yours": "e1"})).json()["id"] for _ in range(2)]
        report("sent twice after a lost connection, it is added once", twice[0] == twice[1] and len([x for x in tasks.load(who) if x["title"] == "Buy eggs"]) == 1)
        tasks.change(who, twice[0], "done", "page")
        report("one without a title can't", (await c.post("/api/tasks", json={"title": "  "})).status_code == 400 and (await c.post("/api/tasks", json={"title": 5})).status_code == 400)
        day = str(TODAY + timedelta(days=3))
        report("it can wait for a day", (await c.put(f"/api/tasks/{made}", json={"action": "later", "rev": mine["rev"], "until": day})).status_code == 200 and task(made)["look_again"] == day)
        report("an old screen can't change it", (await c.put(f"/api/tasks/{made}", json={"action": "done", "rev": mine["rev"]})).status_code == 409 and task(made)["state"] == "later")
        report("it comes back", (await c.put(f"/api/tasks/{made}", json={"action": "back", "rev": task(made)["rev"]})).status_code == 200 and task(made)["state"] == "open")
        report("other actions aren't possible", {(await c.put(f"/api/tasks/{made}", json={"action": a, "rev": task(made)["rev"]})).status_code for a in ("delete", "merge", "", None, ["done"])} == {400})
        report("a day that isn't one is refused", (await c.put(f"/api/tasks/{made}", json={"action": "later", "rev": task(made)["rev"], "until": "soon"})).status_code == 400 and task(made)["state"] == "open")
        await c.put(f"/api/tasks/{made}", json={"action": "done", "rev": task(made)["rev"]})
        shown = await home()
        report("done moves it to the finished ones", task(made)["state"] == "done" and made in [x["id"] for x in shown["finished"]] and made not in [x["id"] for x in shown["tasks"]])
        report("a task that isn't there is refused", (await c.put("/api/tasks/9999", json={"action": "done", "rev": 1})).status_code in (400, 409))

        lamp = parcel("Lamp delivery")
        ink, paper = tasks.add(who, "Buy printer ink")["id"], tasks.add(who, "Order printer cartridges")["id"]
        with whats_new.changing(who) as state:
            state["doubts"].append({"id": 7, "one": ink, "other": paper, "asked": []})
        asked = (await home())["questions"]
        report("both kinds of questions are shown", {q.get("id") or q.get("arrival") for q in asked} == {7, lamp}, asked)
        whats_new._open.clear()
        report("showing them doesn't open them for a bare yes", whats_new.reply_to(who, "Yes.", "Kitchen") is None)
        report("a question that isn't there does nothing", "already" in (await c.post("/api/question", json={"id": 99, "yes": True})).json()["said"])
        report("an answer has to be yes or no", (await c.post("/api/question", json={"id": 7, "yes": "yes"})).status_code == 400)
        late = next(q for q in asked if "arrival" in q)
        said = (await c.post("/api/question", json={"arrival": late["arrival"], "due": late["due"], "yes": False})).json()
        report("not yet leaves it alone for some days", said["ok"] and lamp not in [q.get("arrival") for q in (await home())["questions"]] and task(lamp)["state"] == "waiting", said)
        report("and then it is asked again", lamp in [q.get("arrival") for q in whats_new.questions(who, TODAY + timedelta(days=whats_new.AGAIN_DAYS))])
        await c.post("/api/question", json={"id": 7, "yes": False})
        report("no keeps both", task(ink)["state"] == task(paper)["state"] == "open" and not whats_new.load(who)["doubts"])
        with whats_new.changing(who) as state:
            state["doubts"].append({"id": 8, "one": ink, "other": lamp, "asked": []})
            state["not_yet"] = {}
        await c.post("/api/question", json={"arrival": lamp, "due": late["due"], "yes": True})
        report("yes to a delivery finishes it", task(lamp)["state"] == "done", task(lamp))
        ink, paper = tasks.add(who, "Buy a lamp")["id"], tasks.add(who, "Get a lamp for the desk")["id"]
        with whats_new.changing(who) as state:
            state["doubts"] = [{"id": 9, "one": ink, "other": paper, "asked": []}]
        await c.post("/api/question", json={"id": 9, "yes": True})
        report("yes to the same makes one of two", len([x for x in (ink, paper) if task(x) and task(x)["state"] == "open"]) == 1)
        report("what can't be right is refused", {(await c.post("/api/told", json=g)).status_code for g in ({"tasks": [1]}, {"tasks": {"x": 1}}, {"tasks": {"1": "x"}}, {"news": ["x"]}, {"news": 5})} == {400})


# ---- the chat ----

async def chatting(one, sender):
    real = engines.ask
    ago, sub = 0, a_phone()[0]
    async with web() as c:
        async def see(since=None):
            return (await c.get("/api/chat", params={} if since is None else {"boot": one.boot, "since": since})).json()
        agent = Pretend("It is ", "sunny. ", "Enjoy it.")
        engines.ask = talk(agent)
        engines.heard[one.place] = [(who, {"tasks": {}, "news": [], "notes": False})]
        first = (await c.post("/api/chat", json={"text": "How is the weather?", "yours": "aaaaaaaa1"})).json()["id"]
        await c.post("/api/chat", json={"text": "How is the weather?", "yours": "aaaaaaaa1"})
        chat = one.chat(who)
        await until(lambda: any(m["by"] == "it" and m["state"] == "done" for m in chat.messages))
        got = await see()
        report("a question is answered, as from the phone", [m["text"] for m in got["messages"]] == ["How is the weather?", "It is sunny. Enjoy it."] and agent.asked[0][1:3] == ("Phone", who), (got, agent.asked))
        report("sent twice, it is asked once", len(agent.asked) == 1 and len(chat.messages) == 2)
        report("nothing private is added for the page", "heard" not in json.dumps(got) and "seen" not in json.dumps(got))
        waiting = asyncio.create_task(see(got["version"]))
        await asyncio.sleep(0.1)
        report("without news a request waits", not waiting.done())
        started = time.monotonic()
        chat.add("alert", "Made up")
        report("and answers as soon as there is some", [m["text"] for m in (await waiting)["messages"]] == ["Made up"] and time.monotonic() - started < 1)

        # several answers seen at once: a yes is only about the newest
        old, new = (chat.add("it", f"Answer {n}", heard=[(who, {"tasks": {}, "news": [], "notes": False, "arrival": {"arrival": n, "due": "2026-01-01"}})]) for n in (1, 2))
        told, keep = [], whats_new.told
        whats_new.told = lambda *given: told.append(given[1])
        await c.post("/api/seen", json={"up_to": new["id"]})
        report("only the newest answer's question is open for a yes", "arrival" not in told[-2] and told[-1]["arrival"]["arrival"] == 2, told)
        # an alert in the middle of an answer
        busy, note = chat.add("it", "", state="working"), chat.add("alert", "Reminder")
        await c.post("/api/seen", json={"up_to": note["id"]})
        chat.change(busy, text="Here it is", state="done")
        report("an answer that finishes later isn't seen yet", note["seen"] and not busy["seen"])
        for m in (old, new, busy, note):
            chat.messages.remove(m)
        told = []
        whats_new.told = lambda *given: told.append(given)
        chat.messages[1]["heard"] = [(who, {"tasks": {5: 1}, "news": [], "notes": False})]
        chat.messages[1]["seen"] = False
        await asyncio.sleep(0.05)
        report("an answer doesn't count as told yet", not told)
        await c.post("/api/seen", json={"up_to": chat.messages[1]["id"]})
        await c.post("/api/seen", json={"up_to": chat.messages[1]["id"]})
        report("it does once it was on the screen, one time", len(told) == 1 and told[0][2] == "Phone", told)
        whats_new.told = keep

        engines.ask = talk(slow := Pretend(*["word "] * 200, pause=0.02))
        await c.post("/api/chat", json={"text": "Tell me a story", "yours": "aaaaaaaa2"})
        await c.post("/api/chat", json={"text": "And another", "yours": "aaaaaaaa3"})
        await until(lambda: chat.messages[-1]["text"].startswith("word") or any(m["state"] == "working" and m["text"] for m in chat.messages))
        await c.post("/api/stop", json={})
        await until(lambda: one.running is None)
        await asyncio.sleep(0.05)
        report("stop ends the answer and what is waiting", len(slow.asked) == 1 and [m["state"] for m in chat.messages if m["by"] == "you"][-2:] == ["done", "stopped"] and "stopped" in [m["state"] for m in chat.messages if m["by"] == "it"], [(m["by"], m["state"]) for m in chat.messages])

        engines.ask, keep = talk(Pretend(stuck=True)), away.ANSWER_S
        away.ANSWER_S = 0.1
        await c.post("/api/chat", json={"text": "Hang", "yours": "aaaaaaaa4"})
        await until(lambda: chat.messages[-1]["by"] == "it" and chat.messages[-1]["state"] == "failed")
        report("one that takes too long is given up", chat.messages[-1]["text"] == away.TOO_LONG, chat.messages[-1])
        away.ANSWER_S = keep

        engines.ask = talk(quiet := Pretend("No"))
        await one.answer(who, chat.add("you", "Old one", state="waiting", yours="aaaaaaaa5"), None, time.time() - away.STALE_S - 5)
        report("one that waited too long isn't done", not quiet.asked and "haven’t done anything" in chat.messages[-1]["text"])

        async def broken(*given):
            raise RuntimeError("made up")
            yield
        engines.ask = broken
        await c.post("/api/chat", json={"text": "Break", "yours": "aaaaaaaa6"})
        await until(lambda: chat.messages[-1]["state"] == "failed" and "wrong" in chat.messages[-1]["text"])
        engines.ask = talk(fine := Pretend("Fine."))
        await c.post("/api/chat", json={"text": "Go on", "yours": "aaaaaaaa7"})
        report("after a mistake it goes on with the next", await until(lambda: chat.messages[-1]["text"] == "Fine."), chat.messages[-2:])
        report("messages that make no sense are refused", {(await c.post("/api/chat", json=g)).status_code for g in ({"text": "", "yours": "aaaaaaaa8"}, {"text": "x"}, {"text": "x", "yours": "../../etc"}, {"text": 5, "yours": "aaaaaaaa8"})} == {400})

        heard, keep = [], engines.transcribe

        async def transcribe(audio):
            heard.append(audio)
            return "Turn on the light."
        engines.transcribe = transcribe
        sound = (np.sin(np.arange(16000) / 20) * 9000).astype("<i2").tobytes()
        headers = {"content-type": "application/octet-stream"}
        await c.post("/api/voice?yours=bbbbbbbb1", content=sound, headers=headers)
        await until(lambda: chat.messages[-1]["text"] == "Fine." and chat.messages[-2]["text"] == "Turn on the light.")
        report("a voice message is heard and answered", len(heard) == 1 and heard[0].dtype == np.float32 and 0.2 < abs(heard[0]).max() < 0.4 and fine.asked[-1][0] == "Turn on the light.", chat.messages[-2:])
        report("one that is too long or too short is refused", (await c.post("/api/voice?yours=bbbbbbbb2", content=bytes(phone.VOICE_BYTES + 2), headers=headers)).status_code == 413 and (await c.post("/api/voice?yours=bbbbbbbb3", content=b"x", headers=headers)).status_code == 400)
        engines.transcribe = keep

        engines.ask, before = talk(Pretend("x", pause=0.3)), len(chat.messages)
        sent = [(await c.post("/api/chat", json={"text": f"n {n}", "yours": f"cccccccc{n}"})).status_code for n in range(away.MOST_WAITING + 3)]
        report("only so many can wait", 429 in sent and len(chat.messages) - before <= away.MOST_WAITING + 2, sent)
        await c.post("/api/stop", json={})
        await until(lambda: one.running is None)

        keep = engines.say

        async def say(text, stop):
            spoke.append(text)
            yield b"\0\1" * 100
        spoke, engines.say = [], say
        engines.voice = getattr(engines, "voice", None) or SimpleNamespace(rate=24000)
        answer = chat.add("it", "It is sunny. Take a hat.")
        parts = [await c.get(f"/api/sound/{answer['id']}/{n}") for n in range(4)]
        with wave.open(io.BytesIO(parts[0].content)) as file:
            report("an answer is read aloud, sentence by sentence", file.getnframes() == 100 and file.getframerate() == engines.voice.rate and parts[-1].status_code == 204 and "".join(spoke).count("sunny") == 1, spoke)
        report("nothing else is", (await c.get("/api/sound/99999/0")).status_code == 204)
        engines.say = keep

        # an alert only if nobody looked
        one.state["links"][who]["phones"], phone.UNSEEN_S = [sub], 0.1
        engines.ask = talk(Pretend("Ready."))
        sender.got()
        await c.post("/api/chat", json={"text": "Quick", "yours": "dddddddd1"})
        await until(lambda: chat.messages[-1]["text"] == "Ready.")
        await c.post("/api/seen", json={"up_to": chat.messages[-1]["id"]})
        await asyncio.sleep(0.2)
        report("an answer they saw gives no alert", not sender.got())
        await c.post("/api/chat", json={"text": "Slow", "yours": "dddddddd2"})
        await until(lambda: sender.sent)
        alert = sender.got()
        report("one they didn't see does, without what it says", len(alert) == 1 and alert[0]["body"] == "Your answer is ready." and "Ready." not in json.dumps(alert), alert)

    engines.ask = real
    report("the chat is only in memory", "sunny" not in str(unprotect(one.file().read_bytes())))


# ---- what it starts itself ----

async def alerting(one, sender):
    subs = [a_phone(1)[0], a_phone(2)[0]]
    async with web() as c:
        report("a phone can ask for alerts", (await c.post("/api/alerts", json={"on": subs[0]})).status_code == 200 and one.reaches(who))
        await c.post("/api/alerts", json={"on": subs[0]})
        report("and is kept once", len(one.state["links"][who]["phones"]) == 1)
        report("another address is refused", (await c.post("/api/alerts", json={"on": {**subs[0], "endpoint": "https://evil.example/x"}})).status_code == 400)
        await c.post("/api/alerts", json={"on": subs[1]})
        sender.got()
        report("an alert goes to all their phones", await one.alert(who, "Hello") and len(sender.got()) == 2)
        await c.post("/api/alerts", json={"off": subs[1]["endpoint"]})
        report("one phone can stop them", [p["endpoint"] for p in one.state["links"][who]["phones"]] == [subs[0]["endpoint"]])

    one.here.clear()
    report("something without details says only that", await one.send_to(None, "Your parcel is at the door.") and sender.got()[0]["body"] == "Something is ready for you." and one.chat(who).messages[-1]["text"] == "Your parcel is at the door.")
    one.here[who], phone.UNSEEN_S = time.monotonic(), 0.1
    await one.send_to(None, "Look at this.")
    now = not sender.got()
    await asyncio.sleep(0.3)
    report("somebody who has just left the app still gets the alert", now and [g["body"] for g in sender.got()] == ["Something is ready for you."])
    one.here[who] = time.monotonic()
    await one.send_to(None, "Look at that.")
    await one.seen(who, one.chat(who).messages[-1]["id"])
    await asyncio.sleep(0.3)
    report("and somebody who saw it doesn't", not sender.got())
    await one.send_to(None, "Your parcel is at the door.")
    one.here.clear()
    await asyncio.sleep(0.3)
    sender.got()
    one.state["details"] = True
    await one.send_to(None, "Your parcel is at the door.")
    report("with details it says what", sender.got()[0]["body"] == "Your parcel is at the door.")
    one.state["details"] = False
    kept = phone.Phone(engines, Tailscale(), sender)
    report("what nobody has seen is still there after a restart", [m["text"] for m in kept.chat(who).messages][-1:] == ["Your parcel is at the door."])
    await one.seen(who, one.chat(who).messages[-1]["id"])
    report("and what they saw isn't kept", not phone.Phone(engines, Tailscale(), sender).chat(who).messages)

    # timers
    def set_there(label="pasta"):
        timers.FILE.unlink(missing_ok=True)
        timers.here, timers.chat = "Phone", who
        try:
            timers._add({"kind": "timer", "text": label, "seconds": 1, "at": time.time() - 1, "repeat": "", "echo": "Phone"})
        finally:
            timers.here, timers.chat = "", ""
    set_there()
    due = timers.due()
    report("a timer remembers that it is from the phone", due and due[0]["via"] == "Phone" and due[0]["chat"] == who, due)
    other = telegram.Telegram(engines, None)
    ringing = [asyncio.create_task(one.ring()), asyncio.create_task(other.ring())]
    await until(lambda: any(i.get("sent") for i in timers.due()) or not timers.due())
    left = timers.due()
    got = sender.got()
    report("it rings on the phone, once", [g["body"] for g in got] == ["Your timer is done."] and (not left or left[0]["sent"] == "there"), (got, left))
    sender.wrong, keep = push.Trouble(), away.RING_S
    away.RING_S = 0
    set_there(label="tea")
    await until(lambda: timers.due() and timers.due()[0].get("sent"))
    report("without a connection it is said at home", timers.due() and timers.due()[0]["sent"] == "home", timers.due())
    sender.wrong, away.RING_S = None, keep
    for r in ringing:
        r.cancel()
    await asyncio.gather(*ringing, return_exceptions=True)
    timers.FILE.unlink(missing_ok=True)

    # news and questions
    for x in tasks.load(who):
        if x["state"] in tasks.ACTIVE:
            tasks.change(who, x["id"], "done", "page", x["rev"])
    one.here.clear(), sender.got()
    bill = tasks.add(who, "Pay the water bill")["id"]
    late = NOON + timedelta(minutes=1)
    one.state["links"][who]["since"] = f"{NOON - timedelta(hours=1):%Y-%m-%dT%H:%M:%S}"

    def note(number, reason="due"):
        with whats_new.changing(who) as state:
            state["began"] = str(TODAY)
            state["messages"].append({"at": f"{NOON + timedelta(hours=11):%Y-%m-%dT%H:%M:%S}", "task": number, "reason": reason, "text": "The water bill is due."})
    note(bill)
    night = NOON.replace(hour=3)
    await one.tell(who, night)
    report("nothing at night", not sender.got())
    one.here[who] = time.monotonic()
    await one.tell(who, late)
    report("nothing while the app is open", not sender.got())
    one.here.clear()
    sender.wrong = push.Trouble()
    try:
        await one.tell(who, late)
        failed = False
    except push.Trouble:
        failed = True
    sender.wrong = None
    await one.tell(who, late)
    got = sender.got()
    report("news goes out when there is a connection again", failed and len(got) == 1 and got[0]["body"] == "One thing needs you." and got[0]["url"] == f"/#task={bill}" and "water" not in json.dumps(got).lower(), (failed, got))
    await one.tell(who, late)
    report("once", not sender.got())
    note(bill, "again")
    await one.tell(who, late)
    sender.wrong = push.Trouble(maybe=True)
    note(bill, "third")
    sender.got()
    await one.tell(who, late)
    sender.wrong = None
    await one.tell(who, late)
    report("one that may have arrived isn't sent again", not sender.got())

    for n in (1, 2):
        parcel(f"Chair {n} delivery")
    await one.tell(who, late)
    got = sender.got()
    report("a question gives an alert that doesn't say what it is", [g["body"] for g in got] == ["One question for you."] and "hair" not in json.dumps(got), got)
    await one.tell(who, late)
    report("the next one waits an hour", not sender.got())
    one.asked.clear()
    await one.tell(who, late)
    one.asked.clear()
    second = len(sender.got())
    await one.tell(who, late)
    report("each is sent once", second == 1 and not sender.got())
    late_one = whats_new.questions(who)[0]
    whats_new.settle(who, "not yet", late_one, "phone", follow=False)
    one.asked.clear()
    await one.tell(who, late)
    with whats_new.changing(who) as state:
        state["not_yet"] = {}  # as after some days
    one.asked.clear()
    await one.tell(who, late)
    report("after not yet and some days it alerts again", len(sender.got()) == 1)
    with whats_new.changing(who) as state:
        state["arrivals"] = {}
    report("and an Echo can still ask them", len(open_ := whats_new.questions(who)) == 2 and not {f"{q['arrival']}:{q['due']}" for q in open_} & set(whats_new.load(who)["arrivals"]))

    # Telegram leaves what it starts itself to the phone
    bot = telegram.Telegram(engines, None)
    bot.phone, told = one, []
    bot.state |= {"token": "x", "links": {who: {"id": 1, "name": "A", "since": ""}}}

    async def tell(key):
        told.append(key)
    bot.tell, keep, telegram.CHECK_S = tell, telegram.CHECK_S, 0.01
    working = asyncio.create_task(bot.send_news())
    await asyncio.sleep(0.1)
    quiet = not told
    one.state["links"][who]["phones"] = []
    await asyncio.sleep(0.1)
    report("Telegram only sends news if the phone app doesn't", quiet and told, (quiet, len(told)))
    working.cancel()
    telegram.CHECK_S = keep

    # a phone that always refuses
    one.state["links"][who]["phones"], one.here = [subs[0] | {"since": ""}], {}
    note(bill, "fourth")
    sender.wrong, keep, tries = push.Trouble("refused with 403", again=False), phone.CHECK_S, []
    really = one._send

    async def count(*given):
        tries.append(1)
        await really(*given)
    one._send, phone.CHECK_S, window = count, 0.02, home_settings.ASSISTANT["message_window"]
    home_settings.ASSISTANT["message_window"] = ["00:00", "23:59"]
    working = asyncio.create_task(one.send_news())
    await asyncio.sleep(0.5)
    working.cancel()
    report("one that always refuses isn't asked all the time", 1 <= len(tries) <= 6, len(tries))
    one._send, phone.CHECK_S, home_settings.ASSISTANT["message_window"] = really, keep, window
    one.later.clear()

    # a phone that is gone
    one.state["links"][who]["phones"] = [subs[0] | {"since": ""}]
    sender.wrong = push.Trouble(gone=True, again=False)
    await one.alert(who, "x")
    sender.wrong = None
    report("a phone that doesn't take alerts any more is forgotten", not one.reaches(who))

    # routines
    teller = alerts.Alerts(16000)
    teller.away = {"phone": one}
    one.state["links"][who]["phones"] = [subs[0]]
    one.here.clear()
    heard = await teller.tell({"name": "Briefing", "speak_on": "Phone"}, "Good morning.")
    report("a routine can send to the phone", heard is False and one.chat(who).messages[-1]["text"] == "Good morning." and len(sender.got()) == 1, heard)


# ---- the servers ----

async def serving(one):
    import socket
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    phone.PORT = probe.getsockname()[1]
    phone.RETRY_S = 0.2
    running = asyncio.create_task(one.serve())
    await until(lambda: one.trouble)
    report("a port that is taken only stops the phone app", str(phone.PORT) in one.trouble and not running.done(), one.trouble)
    probe.close()
    good = {"host": HOST, "x-forwarded-for": "100.64.0.1", "tailscale-user-login": ME, "origin": f"https://{HOST}"}
    async with httpx.AsyncClient() as c:
        got = None
        for _ in range(100):
            await asyncio.sleep(0.05)
            try:
                got = await c.get(f"http://127.0.0.1:{phone.PORT}/api/me", headers=good)
                break
            except httpx.ConnectError:
                pass
        report("its own server answers", got is not None and got.json()["linked"], got)
        report("it starts once the port is free", not one.trouble, one.trouble)
        with contextlib.suppress(httpx.TimeoutException):
            await c.get(f"http://127.0.0.1:{phone.PORT}/api/chat", params={"boot": one.boot, "since": 10**6}, headers=good, timeout=0.5)
        await asyncio.sleep(2.5)
        before = one.here[who]
        await asyncio.sleep(2.5)
        report("it notices that a phone has gone", one.here[who] == before)
        held = asyncio.create_task(c.get(f"http://127.0.0.1:{phone.PORT}/api/chat", params={"boot": one.boot, "since": 10**6}, headers=good, timeout=30))
        await asyncio.sleep(0.3)
        started = time.monotonic()
        running.cancel()
        await asyncio.gather(running, held, return_exceptions=True)
        report("and stops quickly, also while a phone is waiting", time.monotonic() - started < 6, time.monotonic() - started)


def page(scale):
    from starlette.testclient import TestClient
    server.app.state.phone = one = phone.Phone(engines, scale, Sender())
    one.state["links"] = {}
    client = TestClient(server.app, base_url=t.OURS, headers={"origin": t.OURS})
    scale.shared = False
    got = client.get("/api/phone?again=true").json()
    report("the Settings page shows what is missing", got["installed"] and got["on"] and not got["shared"], got)
    report("without sharing there is no code", client.post("/api/phone/link", json={"who": who}).status_code == 422)
    scale.shared, scale.port = True, 1234
    report("another program that is shared doesn't count", not client.get("/api/phone?again=true").json()["shared"])
    scale.port, scale.public = phone.PORT, True
    report("it warns if the address is public", client.get("/api/phone?again=true").json()["public"])
    scale.public = False
    made = client.post("/api/phone/link", json={"who": who}).json()
    report("then there is one, with a QR code", made["address"].startswith(f"https://{HOST}/#link=") and len(made["squares"]) == len(made["squares"][0]) > 20, made)
    report("not for somebody who isn't there", client.post("/api/phone/link", json={"who": "nobody"}).status_code == 404)
    report("another website can't make one", client.post("/api/phone/link", json={"who": who}, headers={"origin": "http://evil.example"}).status_code == 403)
    report("the phone's address can't open the Settings page", client.get("/api/phone", headers={"host": HOST}).status_code in (400, 403, 421))
    asyncio.run(one.link(made["address"].split("=")[1], ME, "Alex"))
    got = client.get("/api/phone").json()
    report("the page shows who is linked, without secrets", got["people"][0]["linked"] == "Alex" and one.state["key"] == "" or one.state["key"] not in json.dumps(got), got)
    report("the status and the routine editor know about it", client.get("/api/status").json()["services"]["phone"] is True)
    report("details can be switched on", client.put("/api/phone", json={"details": True}).json()["details"] is True and client.put("/api/phone", json={"details": 1}).status_code == 400)
    one.chat(who).add("it", "Private")
    report("unlinking forgets the phone and the chat", client.post("/api/phone/unlink", json={"who": who}).json()["people"][0]["linked"] is None and not one.chat(who).messages and one.whose(ME) is None)


async def main():
    sealing()
    await delivery()
    scale, sender = Tailscale(), Sender()
    phone.app.state.phone = one = phone.Phone(engines, scale, sender)
    one.look(True)
    await doors(one, scale)
    await lists(one)
    working = asyncio.create_task(one.work())
    await chatting(one, sender)
    working.cancel()
    await asyncio.gather(working, return_exceptions=True)
    await alerting(one, sender)
    await serving(one)


def example(one):
    """Made-up things to look at."""
    engines.ask = talk(Pretend(*"The lamp should arrive tomorrow. The shop is Northwind, and the page is https://example.com/orders/lamp if you want to follow it.".replace(" ", " \0").split("\0"), pause=0.08))

    async def transcribe(audio):
        return "Did the lamp arrive?"

    async def say(text, stop):
        yield (np.sin(np.arange(24000) / 12) * 3000).astype("<i2").tobytes()
    engines.transcribe, engines.say = transcribe, say
    engines.voice = getattr(engines, "voice", None) or SimpleNamespace(rate=24000)
    tasks.add(who, "Pay the water bill", due=str(TODAY + timedelta(days=1)), note="It is 72 dollars and is paid on the city’s website.")
    tasks.add(who, "Call the dentist")
    tasks.add(who, "A task with quite a long name that has to fit on a narrow screen", due=str(TODAY - timedelta(days=2)))
    parcel("Lamp delivery", note="Shipped by Northwind.")
    ink, paper = tasks.add(who, "Buy printer ink")["id"], tasks.add(who, "Order cartridges for the printer")["id"]
    tasks.change(who, tasks.add(who, "Renew the library card")["id"], "done", "page")
    with whats_new.changing(who) as state:
        state["doubts"].append({"id": 7, "one": ink, "other": paper, "asked": []})
        state["news"].append({"id": 3, "sender": "Riverside School", "address": "a@example.com", "text": "The spring concert moved to Friday at 6 PM.", "told": None, "at": f"{NOON:%Y-%m-%dT%H:%M:%S}"})
    one.chat(who).add("alert", "Reminder: take the bins out.")


def show():
    import uvicorn
    server.PORT = 8094
    server.ORIGINS = {"http://localhost:8094", "http://127.0.0.1:8094"}

    @server.asynccontextmanager
    async def nothing(app):
        yield
    server.app.router.lifespan_context = nothing
    scale = Tailscale()
    phone.app.state.phone = server.app.state.phone = one = phone.Phone(engines, scale, Sender())
    server.app.state.telegram = telegram.Telegram(engines, None)
    one.look(True)
    if "--new" not in sys.argv:
        asyncio.run(one.link(one.code_for(who).split("=")[1], ME, "Alex"))
        example(one)

    async def as_tailscale(scope, receive, send):
        if scope["type"] == "http":
            given = {b"host": HOST.encode(), b"x-forwarded-for": b"100.64.0.1", b"tailscale-user-login": ME.encode(), b"tailscale-user-name": b"Alex"}
            headers = [(k, f"https://{HOST}".encode() if k == b"origin" else v) for k, v in scope["headers"] if k not in given]
            scope = scope | {"headers": [*headers, *given.items()]}
        await phone.app(scope, receive, send)

    async def both():
        one_worker = asyncio.create_task(one.work())
        await asyncio.gather(*(uvicorn.Server(uvicorn.Config(a, host="127.0.0.1", port=p, log_level="warning", lifespan="off")).serve() for a, p in ((server.app, 8094), (as_tailscale, 8096))))
        one_worker.cancel()
    asyncio.run(both())


if __name__ == "__main__":
    if not hasattr(engines, "looks"):
        engines.looks = None
    if "--show" in sys.argv:
        show()
    else:
        asyncio.run(main())
        page(Tailscale())
        print(f"{t.failures} failed")
        sys.exit(bool(t.failures))
