"""Telegram, with a made-up one: who gets an answer, the buttons, and the messages that it starts itself. Made-up data only, and nothing goes out.

    python tests/test_telegram.py          run the tests
    python tests/test_telegram.py --show   serve the pages with a made-up bot, on http://localhost:8094
"""

import asyncio
import io
import json
import sys
import threading
import time
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np

import test_admin as t
from test_admin import FakeAgent, engines, report, server

import alerts
import away
import home_settings
import looks
import tasks
import telegram
import timers
import whats_new
from routines import Book
from windows_crypt import unprotect

TOKEN = "123456789:" + "made-up-token_" * 3
ME, OTHER, STRANGER = 111, 222, 666
TODAY = date.today()
NOON = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
who = next(iter(telegram.key_of(p) for p in engines.who.known)) if engines.who and engines.who.known else tasks.HOME


class Bot:
    """Stands in for Telegram's servers."""

    def __init__(self):
        self.calls, self.fail, self.updates = [], {}, []

    async def __call__(self, token, method, **given):
        self.calls.append((method, given))
        if wrong := self.fail.get(method):
            raise wrong
        if method == "getMe":
            if token != TOKEN:
                raise telegram.Trouble(401)
            return {"username": "made_up_bot"}
        if method == "getUpdates":
            found = [u for u in self.updates if u["update_id"] >= given["offset"]]
            if not found:
                await asyncio.sleep(0.02)
            return found
        return {"file_path": "voice/1.oga"} if method == "getFile" else True

    def sent(self, method="sendMessage"):
        found = [g for m, g in self.calls if m == method]
        self.calls = []
        return found


def says(text, user=ME, at=None, kind="private", **more):
    return {"update_id": 1, "message": {"from": {"id": user, "first_name": "Alex"}, "chat": {"id": user if kind == "private" else -5, "type": kind}, "date": at or time.time(), "text": text, **more}}


def press(data, user=ME, chat=None):
    return {"update_id": 1, "callback_query": {"id": "9", "from": {"id": user}, "data": data, "message": {"message_id": 7, "chat": {"id": chat or user}}}}


def buttons(message):
    return {b["text"]: b["callback_data"] for row in (message.get("reply_markup") or {}).get("inline_keyboard", []) for b in row}


async def main():
    bot = Bot()
    one = telegram.Telegram(engines, bot, None)
    task = lambda n: next((x for x in tasks.load(who) if x["id"] == n), None)

    # ---- connecting and linking ----
    report("something that isn't a token is refused without asking Telegram", await one.connect("hello") and not bot.calls)
    report("a wrong token is refused", "doesn't know" in await one.connect(TOKEN[:-1] + "x") and not one.state["token"])
    report("the right one is kept", await one.connect(TOKEN) == "" and one.state["bot"] == "made_up_bot")
    kept = one.file().read_bytes()
    report("it is encrypted on the disk", TOKEN.encode() not in kept and TOKEN in unprotect(kept).decode())
    report("the page never gets it", TOKEN not in json.dumps(telegram.shown(one)))
    bot.calls = []
    for text in ("hello", "/start", "/start wrong-code", "/tasks"):
        await one.take(says(text, STRANGER))
    await one.take(press("d:1:1", STRANGER))
    report("a stranger gets no answer", not bot.sent() and one.words.empty())
    address = one.code_for(who)
    code = address.split("start=")[1]
    report("the address fits what Telegram allows", address.startswith("https://t.me/made_up_bot?start=") and len(code) <= 64 and telegram.qr.make(address))
    await one.take(says(f"/start {code}", ME, kind="group"))
    report("a group can't be linked", not one.state["links"])
    newer = one.code_for(who).split("start=")[1]
    await one.take(says(f"/start {code}"))
    report("only the newest code works", not one.state["links"])
    await one.take(says(f"/start {newer}"))
    report("a code links the account that sends it", one.state["links"][who]["id"] == ME and "linked" in bot.sent()[-1]["text"])
    await one.take(says(f"/start {newer}", STRANGER))
    report("and works once", one.whose(STRANGER) is None and one.whose(ME) == who)
    late = one.code_for(who).split("start=")[1]
    one.codes[late] = (who, time.monotonic() - 1)
    await one.take(says(f"/start {late}", STRANGER))
    report("an old code doesn't work", one.whose(STRANGER) is None)
    report("a restart keeps the link", telegram.Telegram(engines, bot).whose(ME) == who)
    bot.calls = []
    await one.take(says("hello", ME, kind="group"))
    report("nothing is answered in a group", not bot.calls and one.words.empty())

    # ---- buttons ----
    milk = tasks.add(who, "Buy milk")["id"]
    bill = tasks.add(who, "Pay the water bill", due=str(TODAY + timedelta(days=1)), note="It is 72 dollars")["id"]
    await one.take(says("/tasks"))
    shown = bot.sent()[-1]
    report("/tasks lists them with buttons", f"m:{milk}" in buttons(shown).values() and f"m:{bill}" in buttons(shown).values(), shown)
    report("a button is at most 64 bytes", all(len(b.encode()) <= 64 for b in buttons(shown).values()))
    await one.take(press(f"m:{bill}"))
    seen = bot.calls[:]
    opened = bot.sent("editMessageText")[-1]
    report("a press shows the task", "72 dollars" in opened["text"] and {"Done", "Later", "Drop"} <= set(buttons(opened)), opened)
    report("a press is always confirmed", any(m == "answerCallbackQuery" for m, _ in seen))
    done = buttons(opened)["Done"]
    await one.take(press(done, OTHER))
    await one.take(press(done, ME, chat=-5))
    report("a press by somebody else, or elsewhere, does nothing", task(bill)["state"] == "open")
    bot.calls = []
    await one.take(press(buttons(opened)["Later"]))
    later = buttons(bot.sent("editMessageText")[-1])
    report("Later asks for the day", later["Tomorrow"].endswith(str(TODAY + timedelta(days=1))) and task(bill)["state"] == "open", later)
    await one.take(press(later["In 3 days"]))
    report("and hides it until then", task(bill)["state"] == "later" and task(bill)["look_again"] == str(TODAY + timedelta(days=3)))
    bot.calls = []
    await one.take(press(done))
    report("an old button changes nothing", task(bill)["state"] == "later" and "changed" in bot.sent("answerCallbackQuery")[-1]["text"])
    await one.take(press(f"u:{milk}:{task(milk)['rev']}:{TODAY - timedelta(days=1)}"))
    report("a day that has passed isn't taken", task(milk)["state"] == "open")
    bot.calls = []
    now = f"d:{milk}:{task(milk)['rev']}"
    await one.take(press(now))
    finished = bot.sent("editMessageText")[-1]
    await one.take(press(now))
    report("Done finishes it, and twice does no harm", task(milk)["state"] == "done" and "Done" in finished["text"])
    report("the history says where", task(milk)["history"][-1]["by"] == "telegram", task(milk)["history"])
    await one.take(press(buttons(finished)["Put it back"]))
    report("and it can be put back", task(milk)["state"] == "open")
    for bad in ("", "d", "d:x:y", f"d:{milk}", "zz:1:1", "d:999999:1", f"u:{milk}:{task(milk)['rev']}:never", "s:999", "y:999999:2026-01-01"):
        await one.take(press(bad))
    report("made-up buttons do no harm", task(milk)["state"] == "open")
    bot.fail["editMessageText"] = telegram.Trouble(400, why="Bad Request: message is not modified")
    await one.take(press(f"b:{milk}"))
    del bot.fail["editMessageText"]
    report("the same message again is no error", True)

    # ---- questions ----
    asked = []

    async def ask(text, stop, wake_word=False, place="", agent=None):
        asked.append((text, wake_word, place, timers.chat, engines.agent_lock.locked()))
        timers.here = place
        engines.heard[place] = [(who, {"tasks": {milk: 0}, "news": [], "notes": False})] if text == "What's new?" else []
        yield {"data": "It is "}
        yield {"data": "sunny. "}
    real, engines.ask, engines.agent_for = engines.ask, ask, lambda *given: FakeAgent()
    bot.calls = []
    await one.take(says("What's the weather?"))
    await one.answer(*one.words.get_nowait())
    got = bot.calls[:]
    report("a question is answered", bot.sent()[-1]["text"] == "It is sunny." and asked[-1] == ("What's the weather?", True, "Telegram", who, True), (got, asked))
    report("it shows that it is working", any(m == "sendChatAction" for m, _ in got), got)
    report("a timer afterwards isn't meant for Telegram", timers.chat == "")
    await one.take(says("/new"))
    await one.answer(*one.words.get_nowait())
    report("what's new has a button for each task", buttons(bot.sent()[-1]) == {"Buy milk": f"m:{milk}"})
    before = len(asked)
    await one.take(says("Turn off the lights", at=time.time() - 3600))
    report("an old message isn't carried out", one.words.empty() and "Send it again" in bot.sent()[-1]["text"] and len(asked) == before)
    for i in range(away.MOST_WAITING + 1):
        await one.take(says(f"question {i}"))
    report("too many at once are refused", "busy" in bot.sent()[-1]["text"])
    await one.take(says("stop"))
    report("stop drops what is waiting", one.words.empty())
    bot.calls = []
    await one.send(who, "word " * 2000, [[telegram.button("Yes", "y")]])
    parts = bot.sent()
    report("a long answer is split, with the buttons at the end", len(parts) == 3 and all(len(p["text"]) <= 4000 for p in parts) and [bool(buttons(p)) for p in parts] == [False, False, True])
    report("no link is opened for a preview", all(p["link_preview_options"]["is_disabled"] for p in parts))

    import soundfile
    file = io.BytesIO()
    soundfile.write(file, np.sin(np.arange(48000) / 20).astype(np.float32) * 0.3, 48000, format="OGG", subtype="OPUS")

    async def fetch(token, path):
        return file.getvalue()
    one._fetch, heard = fetch, []

    async def transcribe(audio):
        heard.append(audio)
        return "Is it raining?"
    engines.transcribe = transcribe
    await one.take(says("", voice={"file_id": "a", "duration": 1, "file_size": 4000}))
    await one.answer(*one.words.get_nowait())
    report("a voice message is understood", asked[-1][0] == "Is it raining?" and abs(len(heard[0]) - 16000) < 700 and heard[0].dtype == np.float32 and "raining" in bot.sent()[0]["text"], heard and len(heard[0]))
    file = io.BytesIO(b"no sound")
    await one.answer(who, "", {"file_id": "a", "duration": 1})
    report("one that can't be opened is said so", "couldn’t understand" in bot.sent()[-1]["text"])

    # one after another, and who may stop what
    real_people, one.people = one.people, lambda: {who: "Alex", "nina": "Nina"}
    one.state["links"]["nina"] = {"id": OTHER, "name": "Nina", "since": "2026"}
    gate = asyncio.Event()

    async def slow(text, stop, wake_word=False, place="", agent=None):
        while not stop.is_set() and not gate.is_set():
            await asyncio.sleep(0.01)
        yield {"data": "Finished."}
    engines.ask = slow
    working = asyncio.create_task(one.work())
    await one.take(says("a long question"))
    await asyncio.sleep(0.05)
    await one.take(says("a second one"))
    await one.take(says("stop", OTHER))
    report("somebody else's stop leaves mine alone", one.running == who and not one.stop.is_set() and one.words.qsize() == 1)
    await one.take(says("stop"))
    await asyncio.sleep(0.05)
    report("my own stops it", one.running is None and one.words.empty())
    away.ANSWER_S = 0.05
    bot.calls = []
    await one.take(says("a question that takes for ever"))
    await asyncio.sleep(0.3)
    report("an answer that takes too long is stopped", "too long" in bot.sent()[-1]["text"] and not engines.agent_lock.locked())
    away.ANSWER_S = 90
    working.cancel()
    del one.state["links"]["nina"]
    one.people = real_people
    engines.ask = ask
    before = len(asked)
    await one.answer(who, "Turn on the lights", None, time.time() - 3600, time.time())
    report("a message that waited too long isn't carried out either", len(asked) == before and "Send it again" in bot.sent()[-1]["text"])
    await one.take(says("Turn on all lights", forward_origin={"type": "user"}))
    report("a forwarded message isn't carried out", one.words.empty() and "forwarded" in bot.sent()[-1]["text"])
    dropped, by_voice, routines = [], engines.by_voice, engines.routines
    engines.by_voice = None
    engines.routines = SimpleNamespace(forget=lambda place: dropped.append(place), asked=lambda place: None)
    came = time.time()
    await one.answer(who, "Delete the good night routine", None, came, came)
    dropped.clear()
    await one.answer(who, "please", None, came, came)
    report("what was written before a question was seen isn't its answer", dropped == ["Telegram"])
    dropped.clear()
    await one.answer(who, "yes", None, time.time(), time.time() + 1)
    report("what was written afterwards is", not dropped)
    bot.fail["sendMessage"] = telegram.Trouble()
    try:
        await one.answer(who, "Delete it", None, time.time(), time.time() + 1)
    except telegram.Trouble:
        pass
    report("a question that didn't arrive can't be answered", dropped == ["Telegram"])
    bot.fail.clear()
    engines.by_voice, engines.routines = by_voice, routines
    engines.ask = real


    # ---- messages it starts itself ----
    def note(number, at=NOON + timedelta(hours=11, minutes=59), reason="due x", **more):
        with whats_new.changing(who) as state:
            state["began"] = state["began"] or 1.0
            state["messages"].append({"at": at.isoformat(timespec="seconds"), "task": number, "rev": 1, "news": 1, "reason": reason, "text": "x", "buttons": [], **more})
    items = tasks.load(who)
    next(x for x in items if x["id"] == milk)["news"] = 1  # as if an email had said something about it
    tasks._save(who, items)
    one.state["links"][who]["since"] = (NOON - timedelta(hours=1)).isoformat(timespec="seconds")
    note(milk, NOON - timedelta(hours=2), "due before")
    note(milk)
    bot.calls = []
    await one.tell(who, NOON.replace(hour=3))
    report("nothing is sent at night", not bot.sent())
    await one.tell(who, NOON)
    sent = bot.sent()
    report("a message is sent with buttons, but none from before the link", len(sent) == 1 and "Buy milk" in sent[0]["text"] and "Done" in buttons(sent[0]), sent)
    report("it counts as told", task(milk)["told"]["where"] == "Telegram")
    await one.tell(who, NOON)
    report("and is sent once", not bot.sent())
    note(milk, reason="due y")
    tasks.change(who, milk, "done")
    await one.tell(who, NOON)
    report("not for what is finished", not bot.sent())
    tasks.change(who, milk, "open")
    note(milk, NOON + timedelta(hours=11), reason="due z")
    bot.fail["sendMessage"] = telegram.Trouble()
    try:
        await one.tell(who, NOON)
    except telegram.Trouble:
        pass
    bot.fail.clear(), bot.sent()
    one.state["details"] = False
    await one.tell(who, NOON)
    sent = bot.sent()
    report("after no connection it is tried again, and without details it says nothing about it", len(sent) == 1 and "milk" not in sent[0]["text"] and buttons(sent[0]) == {"Show me": "w"}, sent)
    await one.take(press("w"))
    report("and a press asks what's new", one.words.get_nowait()[1] == "What's new?")
    one.state["details"] = True
    note(milk, reason="due unsure")
    bot.fail["sendMessage"] = telegram.Trouble(maybe=True)
    for _ in range(3):
        await one.tell(who, NOON)
    report("a message that may have arrived isn't sent again", len(bot.sent()) == 1)
    bot.fail.clear()
    late = tasks.add(who, "Lamp delivery", due=str(TODAY), state="waiting")["id"]
    items = tasks.load(who)
    next(x for x in items if x["id"] == late).update(kind="delivery", due=str(TODAY - timedelta(days=2)))
    tasks._save(who, items)
    bot.calls = []
    await one.tell(who, NOON)
    sent = bot.sent()
    report("it asks whether a delivery has arrived", len(sent) == 1 and "Has it arrived?" in sent[0]["text"] and "Not yet" in buttons(sent[0]), sent)
    await one.tell(who, NOON)
    report("once", not bot.sent())
    await one.take(press(buttons(sent[0])["Yes, it’s here"]))
    report("yes finishes it", task(late)["state"] == "done" and "is done" in bot.sent("editMessageText")[-1]["text"])
    for n in (1, 2):
        extra = tasks.add(who, f"Chair {n} delivery", due=str(TODAY), state="waiting")["id"]
        items = tasks.load(who)
        next(x for x in items if x["id"] == extra).update(kind="delivery", due=str(TODAY - timedelta(days=2)))
        tasks._save(who, items)
    await one.tell(who, NOON)
    report("there is an hour between two questions", not bot.sent())
    one.asked.clear(), whats_new._open.clear()
    bot.fail["sendMessage"] = telegram.Trouble(maybe=True)
    for _ in range(3):
        await one.tell(who, NOON)
    report("a question that may have arrived isn't asked again", len(bot.sent()) == 1)
    bot.fail.clear()
    first = next(x["id"] for x in tasks.load(who) if x["title"] == "Chair 1 delivery")
    report("a bare yes at home isn't about a question in Telegram", whats_new.reply_to(who, "Yes.", "Kitchen") is None)
    report("but a clear answer is", (whats_new.reply_to(who, "It has arrived.", "Kitchen") or [""])[0] == "arrived")
    report("and a bare yes there is", (whats_new.reply_to(who, "Yes.", "Telegram") or [""])[0] == "arrived")
    whats_new.told(who, {"tasks": {}, "news": [], "notes": False, "arrival": first}, "Kitchen")
    report("a yes in Telegram isn't about a question at home", whats_new.reply_to(who, "Yes.", "Telegram") is None and whats_new.reply_to(who, "Yes.", "Kitchen") is not None)
    whats_new._open.clear(), one.asked.clear()
    for x in tasks.load(who):
        if x["title"].startswith("Chair"):
            tasks.change(who, x["id"], "delete")
    ink = tasks.add(who, "Buy printer ink")["id"]
    with whats_new.changing(who) as state:
        state["doubts"].append({"id": 5, "one": milk, "other": ink, "asked": [], "at": str(TODAY)})
    await one.tell(who, NOON)
    sent = bot.sent()
    report("it asks whether two are the same", len(sent) == 1 and buttons(sent[0]) == {"Yes, the same": "s:5", "No, keep both": "a:5"}, sent)
    await one.take(press("a:5"))
    report("no keeps both", task(ink) and task(milk) and not whats_new.load(who)["doubts"])
    bot.fail["sendMessage"] = telegram.Trouble(403)
    report("after a block nothing more is sent", not await one.send(who, "x") and who in one.silent)
    bot.fail.clear()
    await one.take(says("/help"))
    report("until they write again", who not in one.silent)

    # ---- routines, lookups and timers ----
    bot.calls = []
    teller = alerts.Alerts(16000)
    teller.away = {"telegram": one}
    name = one.people()[who]
    report("a routine can speak to Telegram", await teller.tell({"speak_on": "telegram"}, "Good morning.") is False and bot.sent()[-1]["text"] == "Good morning.")
    one.state["links"], links = {}, one.state["links"]
    report("and says so if nobody is linked", await teller.tell({"speak_on": "Telegram", "person": name}, "Good morning.") is None)
    one.state["links"] = links
    timers.chat, timers.here = who, "Telegram"
    timers._add({"kind": "timer", "text": "pasta", "seconds": 1, "at": time.time() - 1, "repeat": "", "echo": "Telegram"})
    timers._add({"kind": "reminder", "text": "call Nina", "at": time.time() - 1, "repeat": ""})
    timers.chat = timers.here = ""
    bot.calls = []
    ringing = asyncio.create_task(one.ring())
    await teller.check()
    report("the Echos wait for Telegram to have it first", len(timers.load()) == 2)
    await asyncio.sleep(0.2)
    await teller.check()
    sent = [m["text"] for m in bot.sent()]
    report("a timer set there rings there, once", len(sent) == 2 and "pasta" in " ".join(sent) and "Nina" in " ".join(sent), sent)
    report("with nobody at home that is all", not timers.load(), timers.load())

    class Echo:
        name, writer, occupied, requests, stop = "Kitchen", True, False, 0, threading.Event()

        def __init__(self):
            self.said = []

        async def announce(self, text, sound):
            self.said.append((text, time.monotonic()))
            return True
    kitchen, alerts.QUIET_S = Echo(), 0.01
    teller.echos = [kitchen]
    timers.chat = who
    timers._add({"kind": "reminder", "text": "water the plants", "at": time.time() - 1, "repeat": "daily"})
    timers.chat = ""
    await asyncio.sleep(0.7)
    await teller.check()
    left = timers.load()
    report("a reminder is also said at home, and comes again the next day", "plants" in kitchen.said[0][0] and len(left) == 1 and left[0]["at"] > time.time() and "sent" not in left[0], left)
    timers._save([])

    async def hanging(token, method, **given):
        bot.calls.append((method, given))
        await asyncio.sleep(1.5)
        raise telegram.Trouble(maybe=True)
    one._call = hanging
    timers.chat = who
    timers._add({"kind": "timer", "text": "rice", "seconds": 1, "at": time.time() - 1, "repeat": "", "echo": "Telegram"})
    timers.chat = ""
    timers._add({"kind": "timer", "text": "eggs", "seconds": 1, "at": time.time() - 1, "repeat": "", "echo": "Kitchen"})
    kitchen.said.clear()
    began = time.monotonic()
    await teller.check()
    report("a slow Telegram doesn't hold up a timer at home", len(kitchen.said) == 1 and "eggs" in kitchen.said[0][0] and time.monotonic() - began < 1)
    bot.calls = []
    kitchen.said.clear()
    await teller.tell({"speak_on": ["Telegram", "kitchen"], "person": name}, "Good morning.")
    report("nor a routine", kitchen.said and kitchen.said[0][1] - began < 1.4, kitchen.said and kitchen.said[0][1] - began)
    await asyncio.sleep(1)
    await teller.check()
    report("a timer that may have arrived is sent once", not timers.load() and len([1 for m, g in bot.calls if m == "sendMessage" and "rice" in g["text"]]) <= 1, timers.load())
    one._call, away.RING_S = bot, 0
    bot.fail["sendMessage"] = telegram.Trouble()
    timers.chat = who
    timers._add({"kind": "timer", "text": "beans", "seconds": 1, "at": time.time() - 1, "repeat": "", "echo": "Telegram"})
    timers.chat = ""
    kitchen.said.clear()
    await asyncio.sleep(0.7)
    await teller.check()
    report("without a connection a timer is said at home", len(kitchen.said) == 1 and "beans" in kitchen.said[0][0] and not timers.load(), kitchen.said)
    bot.fail.clear()
    ringing.cancel()

    book = Book(t.TEMP / "tg-routines", lambda text: False)
    timers.here = "Telegram"
    tool = next(x for x in book.tools("Alex") if x.tool_name == "change_routine")
    tool(name="Weather", description="Tells the weather", time_24h="08:00", days="daily", steps=["ask: what is the weather today?"])
    made = book.offers.get("Telegram", (0, {}))[1]
    report("a routine made in Telegram knows whose chat it goes to", made.get("speak_on") == "Telegram" and made.get("person") == "Alex", made)
    timers.here = ""

    # ---- fetching ----
    bot.updates = [says("/help") | {"update_id": 40}, {"update_id": 41, "message": {"from": 7}}, says("/tasks") | {"update_id": 42}]
    bot.calls = []
    running = asyncio.create_task(one.run())
    await asyncio.sleep(0.3)
    report("messages are fetched once, also after one that makes no sense", len([g for m, g in bot.calls if m == "sendMessage"]) == 2 and one.offset == 43, one.offset)
    bot.fail["getUpdates"] = telegram.Trouble(401)
    await asyncio.sleep(0.1)
    report("a token that stops working is shown", "new one" in one.trouble, one.trouble)
    bot.fail.clear()
    one.disconnect()
    await asyncio.sleep(0.05)
    bot.calls = []
    await asyncio.sleep(0.1)
    report("disconnecting stops it and forgets everything", not bot.calls and not one.file().exists() and not one.state["links"])
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    report("trouble never shows the token", TOKEN not in str(telegram.Trouble(500, why="x")))
    return one


def page(bot):
    from starlette.testclient import TestClient
    server.app.state.telegram = one = telegram.Telegram(engines, bot)
    client = TestClient(server.app, base_url=t.OURS, headers={"origin": t.OURS})
    report("the page shows that there is no bot", client.get("/api/telegram").json()["bot"] == "")
    report("another website can't connect one", client.put("/api/telegram", json={"token": TOKEN}, headers={"origin": "http://evil.example"}).status_code == 403)
    answer = client.put("/api/telegram", json={"token": f" {TOKEN} "})
    report("the page connects a bot, without getting the token back", answer.json()["bot"] == "made_up_bot" and TOKEN not in answer.text, answer.text)
    made = client.post("/api/telegram/link", json={"who": who}).json()
    report("and gets an address with a QR code", "start=" in made["address"] and len(made["squares"]) == len(made["squares"][0]) > 20)
    report("not for somebody who isn't there", client.post("/api/telegram/link", json={"who": "nobody"}).status_code == 404)
    report("details can be switched off", client.put("/api/telegram", json={"details": False}).json()["details"] is False)
    report("the status knows about it", client.get("/api/status").json()["services"]["telegram"] is False)
    report("it can be disconnected", client.post("/api/telegram/off", json={}).json()["bot"] == "" and not one.file().exists())


if __name__ == "__main__":
    if not hasattr(engines, "looks"):
        engines.looks = None
    if "--show" in sys.argv:
        import uvicorn
        server.PORT = 8094
        server.ORIGINS = {"http://localhost:8094", "http://127.0.0.1:8094"}

        @server.asynccontextmanager
        async def nothing(app):
            yield
        server.app.router.lifespan_context = nothing
        server.app.state.telegram = telegram.Telegram(engines, Bot())
        uvicorn.run(server.app, host="127.0.0.1", port=8094, log_level="warning", lifespan="off")
    else:
        asyncio.run(main())
        page(Bot())
        print(f"{t.failures} failed")
        sys.exit(bool(t.failures))
