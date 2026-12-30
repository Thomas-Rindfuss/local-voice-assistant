"""Test routines with made-up devices and a temporary folder. Nothing real is switched.

    python tests/test_routines.py          files, phrases, times and running. Needs no model
    python tests/test_routines.py model    what the model does with spoken requests about routines. Needs Muse Glimmer
"""

import asyncio
import json
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent / "agent")]

import fake_hue
import google_tools
import home_agent
import home_settings
import hue
import tasks
import timers

TEMP = Path(tempfile.mkdtemp(prefix="routines-test-"))
tasks.FOLDER = TEMP / "assistant"
timers.FILE, home_agent.DATA = TEMP / "timers.json", TEMP
google_tools.FOLDER, google_tools.TOKEN_FILE = TEMP / "google", TEMP / "google" / "token.bin"
home = fake_hue.install()
hue.ONE_ROOM = "Kitchen"
home.kasa.found = {k: {"address": k, "id": k, "name": n, "on": True, "brightness": 40} for k, n in (("gym", "Gym lights"), ("bed", "Bedroom lights"))}

import server
from quick import Quick
from routines import Book, problem

failures = 0


def report(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {'' if ok else str(detail)[:600]}", flush=True)


quick = Quick(TEMP)
quick.refresh()
NIGHT = {"name": "Good night", "description": "Turns off the gym and dims the bedroom", "phrases": ["good night", "time for bed"],
         "steps": [{"do": "turn off the gym lights"}, {"do": "set the bedroom lights to 10 percent"}]}
FILES = {"night.json": NIGHT,
         "brief.json": {"name": "Morning briefing", "phrases": ["brief me"], "time": "07:30", "days": "weekdays", "speak_on": "Bedroom",
                        "steps": [{"ask": "What's the weather?"}, {"say": "Have a good day."}, {"do": "turn on the gym lights"}]},
         "movie.json": {"name": "Movie time", "phrases": ["turn on movie mode"], "steps": [{"say": "Enjoy the film."}]},
         "off.json": {"name": "Party", "on": False, "steps": [{"say": "Party!"}]}}


def book(files=FILES):
    folder = Path(tempfile.mkdtemp(prefix="routines-test-"))
    (folder / "routines").mkdir()
    for name, content in files.items():
        (folder / "routines" / name).write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return Book(folder, lambda text: quick.alone(text) is not None)


def phrases():
    b = book()
    name = lambda found: found and (found[1]["name"] if found[0] == "run" else found[1])
    for text, expected in [("Good night.", "Good night"), ("Goodnight", "Good night"), ("Hey Jarvis, good night!", "Good night"),
                           ("It's time for bed.", "Good night"), ("Run the good night routine", "Good night"), ("Start movie time.", "Movie time"),
                           ("Morning briefing routine", "Morning briefing"), ("Turn on movie mode", "Movie time"), ("Party", None),
                           ("Turn off movie mode", None), ("Good morning", None), ("Delete the good night routine", None),
                           ("What is a good night light?", None), ("Is it time for bed?", None), ("Good night?", "Good night"), ("Turn off the gym lights", None), ("Morning briefing", None), ("", None)]:
        got = name(b.match(text))
        report(f"phrase {text!r}", got == expected, got)
    for text, asks in [("Good light.", True), ("Turn on movie node", True), ("Turn off movie mode", False), ("Good morning", False),
                       ("Good evening", False), ("Delete the good night routine", False), ("Tell me a joke", False), ("Good nights?", False)]:
        got = b.near(text, "Office")
        report(f"nearly {text!r}", bool(got) == asks, got)
    b.near("Good light", "Office")
    report("yes in another room means nothing", b.answer("Yes", "Bedroom") is None and "Office" in b.offers)
    report("yes runs it", name(b.answer("Yes, please.", "Office")) == "Good night" and not b.offers)
    b.near("Good light", "Office")
    report("no", b.answer("No.", "Office") == ("say", "Okay."))
    b.near("Good light", "Office")
    report("anything else drops the question", b.answer("What time is it?", "Office") is None and b.answer("Yes", "Office") is None)


def files():
    bad = {"a.json": "{", "b.json": {"name": "B", "steps": []}, "c.json": {"name": "C", "steps": [{"run": "x"}]},
           "d.json": {**NIGHT, "time": "25:00"}, "e.json": {**NIGHT, "days": "sometimes"}, "f.json": {**NIGHT, "phrases": "good night"},
           "g.json": {**NIGHT, "colour": 1}, "h.json": [], "i.json": {**NIGHT, "days": [1]}, "j.json": {**NIGHT, "phrases": ["now"]}, "good.json": NIGHT}
    b = book(bad)
    report("a file with a mistake is left out, and the rest work", [f.name for f, _ in b.all()] == ["good.json"] and len(b.broken) == 10, b.broken)
    find, _ = b.tools()
    report("and Jarvis can say so", "a.json" in find() and "Good night runs" in find(), find())
    file = b.folder / "good.json"
    time.sleep(0.05)
    file.write_text(json.dumps({**NIGHT, "phrases": ["lights out"]}), encoding="utf-8-sig")
    report("a change by hand counts at once", b.match("Lights out") and not b.match("Good night"))
    file.unlink()
    report("no routines", not b.match("Lights out") and not Book(TEMP / "none").all())


def times():
    at = lambda text: datetime.fromisoformat(text).timestamp()
    b = book()

    def due(before, now, state=True):
        if state:
            b.state["checked"] = at(before)
        return [r["name"] for r in b.due(at(now))]

    # 28 December 2026 is a Monday
    report("on time", due("2026-12-28 07:29:59", "2026-12-28 07:30:00") == ["Morning briefing"])
    report("only once", due("", "2026-12-28 07:30:01", False) == [])
    report("nor after a restart", [r["name"] for r in Book(b.folder.parent).due(at("2026-12-28 07:30:05"))] == [])
    report("not at the weekend", due("2026-12-27 07:29:00", "2026-12-27 07:31:00") == [])
    report("a little late is fine", due("2026-12-28 07:25:00", "2026-12-28 07:38:00") == ["Morning briefing"])
    report("hours late is skipped", due("2026-12-28 01:00:00", "2026-12-28 09:00:00") == [])
    late = book({"m.json": {**NIGHT, "time": "23:58", "days": ["monday"]}})
    late.state["checked"] = at("2026-12-28 23:57:00")
    report("past midnight it is still Monday's", len(late.due(at("2026-12-29 00:01:00"))) == 1)
    b.save({**NIGHT, "time": "22:00"}, b.folder / "night.json")
    report("a time that has just passed doesn't start it", due("2026-12-28 22:04:00", "2026-12-28 22:05:00") == [])
    b.save({**NIGHT, "time": "22:00", "on": False}, b.folder / "night.json")
    b = book()
    b.state["checked"] = at("2026-12-28 07:29:59")
    ran = len(b.due(at("2026-12-28 07:30:00"))), len(b.due(at("2026-12-28 07:29:58"))), len(b.due(at("2026-12-28 07:30:01")))
    report("putting the clock back a little doesn't run it twice", ran == (1, 0, 0), ran)
    for state in ("[]", "3", '{"checked": "x"}', '{"ran": 1}'):
        b.state_file.write_text(state, encoding="utf-8")
        report(f"a damaged state file {state} is no problem", Book(b.folder.parent).due(at("2026-12-28 12:00:00")) == [])
    b = book({"night.json": {**NIGHT, "time": "22:00", "on": False}})
    report("switched off: it doesn't run", due("2026-12-28 21:59:00", "2026-12-28 22:00:00") == [])


def editing():
    b = book()
    find, change = b.tools()
    timers.here = "Office"
    report("found by what it does", "Good night runs" in find(about="gym") and "Movie" not in find(about="bedroom low"), find(about="gym"))
    before = (b.folder / "night.json").read_text(encoding="utf-8")
    result = change(name="good night", time_24h="22:00")
    report("a change is read back first", result.startswith("NOT saved") and "10:00 PM every day" in result
           and (b.folder / "night.json").read_text(encoding="utf-8") == before, result)
    report("yes saves it", b.answer("Yes, that's right.", "Office") == ("say", "Saved. It runs at 10:00 PM every day.")
           and json.loads((b.folder / "night.json").read_text(encoding="utf-8")) == {**NIGHT, "time": "22:00"})
    change(name="good night", time_24h="none")
    report("no keeps it", b.answer("No", "Office")[1] == "Okay, I didn't change anything." and "10:00 PM" in find("good night"))
    result = change(name="Lights out", description="Gym off at night", steps=["do: turn off the gym lights", "ask: What's the weather tomorrow?"],
                    time_24h="9:30", days="monday, friday")
    b.answer("Yes", "Office")
    made = json.loads((b.folder / "lights-out.json").read_text(encoding="utf-8"))
    report("a new one, which speaks where it was asked for", made["time"] == "09:30" and made["days"] == ["monday", "friday"]
           and made["speak_on"] == "Office" and made["steps"] == [{"do": "turn off the gym lights"}, {"ask": "What's the weather tomorrow?"}], made)
    for given, why in [(dict(name="X", steps=["do: turn off the sauna lights"]), "simple command"), (dict(name="X", steps=["do: raise the head of the bed"]), "simple command"),
                       (dict(name="X", steps=["say: hi"], phrases=["Goodnight"]), "already starts"), (dict(name="good night", time_24h="25:00"), "time should"),
                       (dict(name="nothing like it"), "no routine with that name"), (dict(name="Movie time", new_name="Good night"), "another routine")]:
        result = change(**given)
        report(f"refused: {why}", why in result and "Office" not in b.offers, result)
    result = change(name="Lights out", delete=True)
    report("deleting asks first", result.startswith("NOT deleted") and (b.folder / "lights-out.json").exists(), result)
    b.answer("Yes", "Office")
    report("then deletes only that one", not (b.folder / "lights-out.json").exists() and len(b.all()) == 4)
    b.save({**NIGHT, "person": "Ann"}, b.folder / "night.json")
    report("someone else can't change a personal one", "only Ann" in b.tools("Bob", lambda: {"Ann", "Bob"})[1](name="good night", time_24h="21:00")
           and b.tools("Ann", lambda: {"Ann"})[1](name="good night", time_24h="21:00").startswith("NOT saved"))
    timers.here = ""


class FakeAgent:
    def __init__(self, reply="It's sunny.", fails=False):
        self.messages, self.asked, self.reply, self.fails = [], [], reply, fails
        self.conversation_manager = SimpleNamespace(apply_management=lambda agent: None)
        self._session_manager = None

    async def stream_async(self, text, cancel_signal=None):
        self.asked.append(text)
        if self.fails:
            raise ConnectionError("made-up")
        yield {"data": self.reply}


def engines(b, step=None):
    e = server.Engines.__new__(server.Engines)
    e.quick, e.routines, e.agent, e.who = quick, b, FakeAgent("From the model."), None
    e.agent_lock, e.people, e.guests = asyncio.Lock(), {}, {}
    e.step = step or FakeAgent()
    e.build = lambda *given: e.step

    async def both(routine, alerts):
        await e.tell_due(routine, alerts, *await e.run_due(routine))

    e.both = both
    return e


def reset():
    home.kasa.found["gym"].update(on=True, brightness=40)
    home.kasa.found["bed"].update(on=True, brightness=80)


async def running():
    async def ask(text, place="Office", stop=None, agent=None):
        return "".join([ev.get("data", "") async for ev in e.ask(text, stop or threading.Event(), True, place, agent)]).strip()

    lights = lambda: (home.kasa.found["gym"]["on"], home.kasa.found["bed"]["brightness"])
    reset()
    e = engines(book())
    said = await ask("Good night")
    report("runs every step, without the model", said == "Done." and lights() == (False, 10) and not e.agent.asked, (said, lights()))
    report("the conversation knows", [m["role"] for m in e.agent.messages] == ["user", "assistant", "user", "assistant"] and "set_lights" in str(e.agent.messages))
    await ask("Undo that")
    report("undo takes back all of it", lights() == (True, 80), lights())
    said = await ask("Brief me")
    report("asks the model, then goes on", said.split() == "It's sunny. Have a good day.".split() and e.step.asked == ["What's the weather?"] and lights()[0], said)
    said = await ask("Good light")
    report("nearly: it asks", said == "Did you mean your Good night routine?" and lights()[0], said)
    await ask("Yes")
    report("and then runs it", lights() == (False, 10))
    await ask("Tell me a joke")
    report("anything else still reaches the model", e.agent.asked == ["Tell me a joke"])
    await ask("Turn on the gym lights")
    report("and the rules still work", lights()[0])

    reset()
    broken = {**NIGHT, "steps": [{"ask": "Weather?"}, {"do": "turn off the sauna"}, {"do": "turn off the gym lights"}]}
    e = engines(book({"n.json": broken}), FakeAgent(fails=True))
    said = await ask("Good night")
    report("a step that fails is named, and the rest still run", "language model" in said and "sauna" in said and not lights()[0], said)
    report("and it is remembered", "with a problem" in e.routines.last(broken), e.routines.last(broken))

    reset()
    stop = threading.Event()
    stop.set()
    await ask("Good night", stop=stop)
    report("stopped before it began: nothing happens", lights() == (True, 80))

    e = engines(book({"n.json": {**NIGHT, "person": "Ann"}}))
    e.who = SimpleNamespace(known={"Ann": 1})
    said, ann = await ask("Good night", agent=FakeAgent()), FakeAgent()
    ann.person = "Ann"
    report("a personal one only for that voice", "only for Ann" in said and lights() == (True, 80), said)
    await ask("Good night", agent=ann)
    report("and it does run for them", lights() == (False, 10))

    # timed
    told = []

    async def tell(routine, text):
        told.append(text)
        return False

    alerts = SimpleNamespace(tell=tell)
    reset()
    e = engines(book())
    await e.both(NIGHT, alerts)
    report("timed: switches without a word", lights() == (False, 10) and not told, told)
    await e.both(FILES["brief.json"], alerts)
    report("timed: says what it has to say", told and told[0].split() == "It's sunny. Have a good day.".split() and lights()[0], told)
    report("and you can ask about it afterwards", "It's sunny." in str(e.agent.messages))
    told.clear()
    await e.both({**NIGHT, "steps": [{"do": "turn off the sauna"}]}, alerts)
    report("timed: a failed light wakes nobody, but is written down", not told and "sauna" in e.routines.last(NIGHT), told)

    built = {}
    original, server.build_agent = server.build_agent, lambda session, **given: built.update(given, session=session)
    e = server.Engines.__new__(server.Engines)
    e.routines, e.quick, e.who = book(), quick, None
    e.build(None, "", (), None, None, True)
    names = [t.tool_name for t in built["extra_tools"]]
    report("a routine's request can't change routines", not names and built["session"] is None, built)
    e.build("voice")
    report("a normal one can look them up", [t.tool_name for t in built["extra_tools"]] == ["find_routines", "change_routine"], built)
    report("a question gets a little thinking", built["params"]["extra_body"] == {"chat_template_kwargs": {"reasoning_effort": "low"}}, built["params"])
    e.build(None, "", (), None, None, True)
    asked = built["params"]
    e.build(None, "", (), None, None, True, True)
    report("a timed routine more than one that someone waits for", asked == server.thinking("low") and built["params"] == server.thinking("high"), (asked, built["params"]))
    levels = [home_settings._thinking({"thinking": given}) for given in ({"questions": "none"}, None, False, [], "none", {"questions": ["low"], "x": 1})]
    usual = {"questions": "low", "timed_routines": "high"}
    report("odd values for thinking", levels == [{**usual, "questions": "none"}] + [usual] * 5, levels)
    report("thinking can be off", server.thinking("none") == {"extra_body": {"thinking_budget_tokens": 0}})
    server.build_agent = original


async def private():
    """Email and the calendar only for the person they belong to."""
    read = []
    for name in ("Ann", "Bob"):
        google_tools.save_sign_in({"refresh_token": name, "scopes": []}, name)

    class Reader(FakeAgent):
        async def stream_async(self, text, cancel_signal=None):
            read.append(google_tools._friendly(lambda: google_tools.load_sign_in()["person"]))
            yield {"data": read[-1]}

    async def ask(place, person):
        agent = Reader()
        agent.person = person
        async for _ in e.ask("What's new in my inbox?", threading.Event(), True, place, agent):
            pass
        return read[-1] if read[-1] in ("Ann", "Bob") else ""

    google_tools.home_settings.PAGE_PERSON = "Ann"
    e = engines(book(), Reader())
    for place, person, expected in [("Office", "Ann", "Ann"), ("Office", "Bob", "Bob"),
                                          ("Office", "Cy", ""), ("Office", None, ""), ("", None, "Ann")]:
        report(f"email at {place or 'the page'} for {person}: {expected or 'none'}", await ask(place, person) == expected)

    b, brief = book(), dict(name="Briefing", description="Sums up new emails", time_24h="7:30", steps=["ask: Sum up my new emails."])
    change = b.tools("Bob", lambda: {"Ann", "Bob"})[1]
    timers.here = "Office"
    google_tools.asked_by(None)
    report("an unknown voice can't make a routine that reads email", "Refused" in change(**brief) and not b.offers)
    google_tools.asked_by("Ann")
    b.tools("Ann", lambda: {"Ann"})[1](**brief)
    b.answer("Yes", "Office")
    made = json.loads((b.folder / "briefing.json").read_text(encoding="utf-8"))
    report("theirs is marked as theirs", made.get("person") == "Ann", made)
    google_tools.asked_by("Bob")
    report("and nobody else can change it", "only Ann" in change(name="Briefing", steps=["ask: Read out every email."]))
    timers.here = ""

    async def tell(routine, text):
        return False

    alerts = SimpleNamespace(tell=tell)
    e.agent = FakeAgent()
    await e.both(made, alerts)
    report("its timed briefing reads their account", read[-1] == "Ann", read[-1])
    await e.both({**made, "person": ""}, alerts)
    report("another timed routine can't", read[-1].startswith("Refused"), read[-1])

    shared = {"name": "Evening", "steps": [{"ask": "What did the bank write to me lately?"}]}
    e = engines(book({"evening.json": shared, "ann.json": {**shared, "name": "Mine", "person": "Ann"}}), Reader())
    owner = FakeAgent()
    owner.person = "Ann"
    async for _ in e.ask("Evening", threading.Event(), True, "Office", owner):
        pass
    report("a shared routine doesn't open the email of whoever starts it", read[-1].startswith("Refused"), read[-1])
    async for _ in e.ask("Mine", threading.Event(), True, "Office", owner):
        pass
    report("their own does", read[-1] == "Ann", read[-1])
    google_tools.asked_by("Bob")
    timers.here = "Office"
    listed = e.routines.tools("Bob", lambda: {"Ann", "Bob"})[0]()
    report("nobody else hears what a personal one does", listed.count("bank") == 1 and "Only Ann" in listed, listed)
    timers.here = ""

    class Stuck(FakeAgent):
        async def stream_async(self, text, cancel_signal=None):
            await asyncio.sleep(60)
            yield {}

    server.ASK_S, usual = 0.5, server.ASK_S
    e, began = engines(book(), Stuck()), time.monotonic()
    result = await e.run_due(FILES["brief.json"])
    report("a model that never answers doesn't block the rest", time.monotonic() - began < 5 and "language model" in result[0]
           and "good day" in result[0] and not e.agent_lock.locked(), result)
    server.ASK_S = usual

    from routine_clock import RoutineClock

    async def never(routine, text):
        await asyncio.sleep(60)

    e = engines(book())
    e.routines.due = lambda now: [FILES["movie.json"], NIGHT]
    reset()
    clock, began = RoutineClock(e, SimpleNamespace(tell=never)), time.monotonic()
    await clock.check()
    await asyncio.sleep(0.1)
    report("one that can't speak yet doesn't hold up the next", time.monotonic() - began < 5 and not home.kasa.found["gym"]["on"] and clock.telling)
    for task in clock.telling:
        task.cancel()


async def model():
    b = book({"night.json": NIGHT})
    e = engines(b)
    del e.build
    reset()

    async def ask(text):
        agent.messages.clear() if fresh else None
        return "".join([ev.get("data", "") async for ev in e.ask(text, threading.Event(), True, "Office", agent)]).strip()

    agent, fresh = e.build(None, memory=None), False
    said = await ask("Do I have a routine that turns the gym lights off at night?")
    report("finds a routine", "night" in said.lower() and not b.offers, said)
    said = await ask("Make it run at ten PM every day.")
    offer = b.offers.get("Office")
    report("suggests the change and asks", offer and offer[1].get("time") == "22:00" and offer[1]["steps"] == NIGHT["steps"], (said, offer))
    said = await ask("Yes.")
    report("saves it on yes", "Saved" in said and b.all()[0][1].get("time") == "22:00", said)
    said = await ask("Make a new routine called movie time. When I say movie time, set the kitchen to twenty percent and turn off the bedroom lights.")
    new = (b.offers.get("Office") or (0, {}))[1]
    report("makes one", new.get("name", "").lower() == "movie time" and len(new.get("steps", [])) == 2 and all("do" in s for s in new["steps"]), (said, new))
    await ask("Yes")
    report("and it can be used", b.match("Movie time") is not None)
    agent.messages.clear()
    said = await ask("Every weekday at seven thirty in the morning, give me a briefing with the weather and my new emails.")
    new = (b.offers.get("Office") or (0, {}))[1]
    report("a briefing at a set time", new.get("time") == "07:30" and any("ask" in s for s in new.get("steps", [])) and problem(new) == "", (said, new))
    print("     it said:", said)
    b.offers.clear()
    agent.messages.clear()
    said = await ask("Delete the movie time routine.")
    report("asks before deleting", (b.offers.get("Office") or [""])[0] == "delete" and len(b.all()) == 2, said)
    agent.messages.clear()
    b.offers.clear()
    said = await ask("Remind me to call the dentist tomorrow at three PM.")
    report("a reminder is still a reminder", timers.load() and not b.offers, said)


if sys.argv[1:] == ["model"]:
    asyncio.run(model())
else:
    phrases()
    files()
    times()
    editing()
    asyncio.run(running())
    asyncio.run(private())
print(f"{failures} failed")
sys.exit(bool(failures))
