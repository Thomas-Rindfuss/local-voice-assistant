"""The setup assistant on the Echos: who may hear and change what, and the spoken yes. Made-up data only.

    python tests/test_helper_voice.py          run the tests, without a model
    python tests/test_helper_voice.py model    ask the real voice assistant (needs Muse Glimmer)
"""

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_admin as t
from test_admin import engines, home_settings, report, server

import helper
import helper_questions
import helper_voice
import voices
from activity import Entry
from looking import Asked

ENTRY = helper_questions.entry
home_settings.FULL_DETAILS = False


class Setup:
    """Stands in for the setup assistant's model."""

    def __init__(self, tools, do):
        self.tools, self.do = {x.tool_name: x for x in tools}, do

    async def stream_async(self, text):
        yield {"data": "Let me look. "}
        yield {"event": {"contentBlockStart": {"start": {"toolUse": {"name": "x"}}}}}
        said = self.do(lambda name, /, **given: self.tools[name](**given), self.tools)
        yield {"data": await said if asyncio.iscoroutine(said) else said}


class Main:
    """Stands in for the voice assistant's model, which hands every question on."""

    def __init__(self, person=None):
        self.person, self.messages, self.asked = person, [], 0
        self.conversation_manager, self._session_manager = SimpleNamespace(apply_management=lambda agent: None), None

    def cancel(self, message=None, after_current_tools=False):
        self.messages.append({"role": "assistant", "content": [{"text": message}]})

    async def stream_async(self, text, cancel_signal=None):
        self.asked += 1
        self.messages.append({"role": "user", "content": [{"text": text}]})
        await engines.by_voice.help(text)
        yield {"message": {"role": "user", "content": []}}


def say(text, agent, do=None, place="Office", stop=None):
    """Say something to an Echo. What it answers."""
    engines.helper.build = lambda chat, hearing=None: Setup(engines.helper.tools(chat, hearing), do or (lambda use, tools: "Hello."))

    async def go():
        engines.agent_lock = asyncio.Lock()
        t.state.voice_lock = asyncio.Lock()
        return "".join([e.get("data", "") async for e in engines.ask(text, stop or threading.Event(), True, place, agent)])
    said = asyncio.run(go()).strip()
    engines.replied(place)
    return said


def start(known=("Alex", "Sam")):
    engines.helper = helper.Helper(engines, t.state.links)
    engines.by_voice = helper_voice.ByVoice(engines, t.state)
    engines.looking = SimpleNamespace(asked=None, step_aside=lambda: None)
    engines.who = SimpleNamespace(known={name: 1 for name in known}) if known else None
    home_settings.change({"clock": 12, "thinking": {"questions": "low"}, "research_minutes": 5})
    engines.apply_settings()


def changes():
    start()
    alex, sam, guest = Main("Alex"), Main("Sam"), Main()
    clock = lambda use, tools: use("propose_settings", clock=24) and "Here you go."
    said = say("Use the 24-hour clock", alex, clock)
    report("the change is read out by code", said == "Here you go. This would change. Clock: from the 12-hour clock to the 24-hour clock. Shall I do it?", said)
    report("nothing is changed yet", not home_settings.CLOCK_24)
    report("the conversation has the whole answer", alex.messages[-1]["content"][0]["text"] == said, alex.messages)
    before = alex.asked
    said = say("Yes, please.", alex)
    report("yes changes it, without the model", said == "Done." and home_settings.CLOCK_24 and alex.asked == before, said)
    entry = engines.activity.read()[0][0]
    report("and the log says so", entry["by"] == "rule" and entry["steps"][-1]["name"] == "change_settings" and "24" in entry["steps"][-1]["input"], entry)
    report("only once", say("Yes", alex) == "Hello." and alex.asked == before + 1)

    twelve = lambda use, tools: use("propose_settings", clock=12) and ""
    say("12", alex, twelve)
    report("no", say("No thanks", alex) == "Okay, I didn't change anything." and home_settings.CLOCK_24 and say("Yes", alex) == "Hello." and home_settings.CLOCK_24)
    say("12", alex, twelve)
    say("What's the weather?", alex)
    report("another request drops the question", say("Yes", alex) == "Hello." and home_settings.CLOCK_24)
    say("12", alex, twelve)
    report("yes from somebody else", "didn't change" in say("Yes", sam) and home_settings.CLOCK_24)
    say("12", alex, twelve)
    report("yes from an unknown voice", "didn't change" in say("Yes", guest) and home_settings.CLOCK_24)
    say("12", alex, twelve)
    report("yes on another Echo", say("Yes", alex, place="Kitchen") == "Hello." and home_settings.CLOCK_24)
    engines.by_voice.offers["Office"] = (*engines.by_voice.offers["Office"][:2], time.monotonic() - 61)
    report("yes too late", say("Yes", alex) == "Hello." and home_settings.CLOCK_24)
    say("12", alex, twelve)
    home_settings.change({"clock": 12}), home_settings.change({"thinking": {"questions": "low"}})
    engines.apply_settings()
    report("changed on the page meanwhile", "in the meantime" in say("Yes", alex) and not home_settings.CLOCK_24)
    engines.routines.offers["Office"] = ("delete", {"name": "Night"}, Path("nowhere"), time.monotonic())
    say("24", alex, clock)
    report("a yes can only mean one thing", "Office" not in engines.routines.offers)
    engines.by_voice.forget("Office")

    say("24", alex, clock)
    report("the wake word alone isn't a yes", say("Jarvis.", alex) == "Hello." and not home_settings.CLOCK_24)
    say("24", alex, clock)
    engines.routines.offers["Office"] = ("delete", {"name": "Night"}, Path("nowhere"), time.monotonic())
    report("nor does a yes leave a second question behind", say("Yes", alex) == "Done." and "Office" not in engines.routines.offers)
    home_settings.change({"clock": 24})
    engines.apply_settings()
    twice, once = [], Main.stream_async

    async def both(self, text, cancel_signal=None):
        twice.extend(await asyncio.gather(engines.by_voice.help(text), engines.by_voice.help("Is everything working?")))
        yield {"message": {"role": "user", "content": []}}
    Main.stream_async = both
    said = say("12", alex, twelve)
    Main.stream_async = once
    report("two questions at once: what is asked is what was read out", "Shall I do it?" in said and twice[1].startswith("Only one") and "12-hour" in said, (said, twice))
    stop = threading.Event()

    async def cut(self, text, cancel_signal=None):
        await engines.by_voice.help(text)
        stop.set()  # the wake word, just before it is spoken
        yield {"message": {"role": "user", "content": []}}
    engines.by_voice.forget("Office")
    Main.stream_async = cut
    said = say("12", alex, twelve, stop=stop)
    Main.stream_async = once
    report("a change that nobody heard is dropped", said == "" and not engines.by_voice.offers, said)

    got = []
    for person, agent in (("unknown", guest),):
        say("24", agent, lambda use, tools: got.append(use("propose_settings", clock=24)) or "Sorry.")
    report("an unknown voice can't prepare a change", got == [helper_voice.NOT_KNOWN] and not engines.by_voice.offers, got)
    for given in ({"match": 0.3}, {"mismatch": 0.1}, {"same_person_seconds": 600}, {"forget_unknown_seconds": 600}, {"activity_full_details": True}, {"activity_days": 0}, {"clock": 24, "match": 0.3}):
        got.clear()
        say("x", alex, lambda use, tools: got.append(use("propose_settings", **given)) or "Sorry.")
        report(f"only on the page: {given}", got == [helper_voice.PAGE_ONLY] and not engines.by_voice.offers, got)
    start(known=())
    got.clear()
    say("24", Main(), lambda use, tools: got.append(use("propose_settings", clock=24)) or "Sorry.")
    report("without voice profiles, an Echo can't change settings", got == [helper_voice.NOT_KNOWN], got)
    said = say("24", Main(), clock, place="")
    report("the page can", "Shall I do it" in said and say("Yes", Main(), place="") == "Done." and home_settings.CLOCK_24, said)

    start()
    voices.FOLDER, real = voices.FOLDER, voices.download
    fetched = []
    voices.download = lambda name: fetched.append(name) or (_ for _ in ()).throw(OSError("offline"))
    other = next(v for v in voices.VOICES if not voices.here(v))
    said = say("Another voice", alex, lambda use, tools: use("propose_settings", speaking_voice=other) and "")
    report("another voice: the download is said, and nothing fetched yet", "It also downloads" in said and "Apply" not in said and not fetched, said)
    said = say("Yes", alex)
    report("a download that fails", said.startswith("That didn't work") and fetched == [other] and engines.voice.name == "alba", said)
    voices.download = real


def ears():
    start()
    engines.activity.clear()
    rows = [ENTRY(50, "alex plain", "model", 2, said="alex answer", steps=[helper_questions.thought(1, "alex thought")], full=False),
            ENTRY(40, "sam plain", "model", 2, said="sam answer", person="Sam", steps=[helper_questions.used("web_search", 1, {"q": "sam query"}, "sam result")], full=False),
            ENTRY(30, "alex email", "model", 2, said="secret answer", tools=["read_email"], sensitive=True),
            ENTRY(20, "alex old", "model", 2, said="older secret"), ENTRY(10, "alex open", "model", 2, said="open answer", sensitive=False)]
    at = engines.activity.folder / f"{time.strftime('%Y-%m-%d')}.jsonl"
    at.parent.mkdir(parents=True, exist_ok=True)
    days = {}
    for r in rows:
        days.setdefault(r["at"][:10], []).append(json.dumps(r))
    for day, lines in days.items():
        (at.parent / f"{day}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def told(person, page=False, profiles=True, **given):
        tools = {x.tool_name: x for x in engines.helper.tools(helper.Chat(), helper_voice.Hearing(person, page, profiles))}
        return tools["look_at_log"](most=15, **given) + "".join(tools["open_log_entry"](entry_id=r["id"]) for r in rows if not given), tools

    text, tools = told("Alex")
    report("your own requests", all(w in text for w in ("alex plain", "alex answer", "alex thought", "alex open", "open answer")), text)
    report("not what was private, or may have been", not any(w in text for w in ("alex email", "secret", "alex old")) and "it was private" in text, text)
    report("not somebody else's", not any(f"sam {w}" in text for w in ("plain", "answer", "query", "result")) and "somebody else" in text, text)
    report("searching doesn't give it away", "somebody else" not in told("Alex", words="sam plain")[0] and "private" not in told("Alex", words="secret")[0], told("Alex", words="sam plain")[0])
    Hearing = helper_voice.Hearing
    sams = {**ENTRY(5, "sam", "model", 2, person="Sam", said="x", tools=["check_email"]), "routine": "Sam's plan", "voice": "sounds like Sam"}
    text = helper.in_full(Hearing("Alex", False, True).entry(sams))
    report("nor which routine and tools", not any(w in text for w in ("plan", "check_email", "sounds like", "Sam")), text)
    page = {**ENTRY(5, "What did Sam ask?", "model", 2, person=None, said="Sam asked for a lawyer", tools=["setup_help"]), "sensitive": False}
    report("nor what the page told about it", all("lawyer" not in helper.in_full(Hearing(p, False, True).entry(page)) for p in ("Alex", None)) and "lawyer" in helper.in_full(Hearing(None, True, True).entry(page)))
    today = at.parent / f"{time.strftime('%Y-%m-%d')}.jsonl"
    kept = today.read_text(encoding="utf-8") if today.exists() else ""
    many = [ENTRY(9, "alex pasta", "model", 2, said="pasta one", full=False)] + [ENTRY(3, "sam pasta", "model", 2, person="Sam", full=False) for _ in range(20)]
    for n, r in enumerate(many):
        r["id"] = f"{float(r['id']) + n / 1000:.6f}"
    today.write_text(kept + "".join(json.dumps(r) + "\n" for r in many), encoding="utf-8")
    text = {x.tool_name: x for x in engines.helper.tools(helper.Chat(), Hearing("Alex", False, True))}["look_at_log"](words="pasta", most=1)
    report("a search finds your own behind theirs, and doesn't count theirs", "alex pasta" in text and "older ones" not in text, text)
    today.write_text(kept, encoding="utf-8")
    text = told(None)[0]
    report("an unknown voice hears nobody's words", "alex" not in text.lower().replace("alex, ", "").replace("alex:", "").replace("alex 0.58", "").replace("-> alex", ""), text)
    report("no tool for routines, or for anything on the page", "propose_routine" not in tools)
    text = told(None, profiles=False)[0]
    report("without profiles, everybody's but what was private", "sam answer" in text and "secret" not in text)
    text = told(None, page=True)[0]
    report("aloud on the page the same", "sam answer" in text and "secret" not in text)

    for file, _ in engines.routines.all():
        file.unlink()
    engines.routines.save({"name": "Sam's", "person": "Sam", "phrases": ["one two three"], "steps": [{"say": "sam words"}]})
    engines.routines.save({"name": "All", "phrases": ["four five six"], "steps": [{"say": "all words"}]})
    text = tools["see_routines"]()
    report("somebody else's routine isn't told", "all words" in text and "sam words" not in text, text)

    for names, unknown, before, sensitive in ((("read_email",), False, False, True), ((), True, False, True), ((), False, True, True), (("set_lights",), False, False, False)):
        e = Entry("x", "Office", None if unknown else "Alex", private_before=before, unknown=unknown, full=True)
        e.names.update(names)
        report(f"the log marks it: {names, unknown, before}", e.finished()["sensitive"] is sensitive)
    report("and only with full details", "sensitive" not in Entry("x").finished())


def trouble():
    start()
    alex = Main("Alex")

    async def slow():
        await asyncio.sleep(30)

    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    began = time.monotonic()
    said = say("x", alex, lambda use, tools: slow(), stop=stop)
    report("interrupting it", said == "" and time.monotonic() - began < 2 and not engines.by_voice.offers, said)
    helper_voice.LONGEST_S = 0.5
    report("too slow", "too long" in say("x", alex, lambda use, tools: slow()))
    helper_voice.LONGEST_S = 30

    async def late(use):
        use("propose_settings", clock=24)
        raise OSError("no model")
    said = say("x", alex, lambda use, tools: late(use))
    report("an error prepares nothing", "went wrong" in said and not engines.by_voice.offers, said)
    engines.looking.asked = Asked(threading.Event())
    report("not in a routine", "only works when someone asks" in asyncio.run(engines.by_voice.help("x")))


def the_model():
    """The real voice assistant and the real setup assistant, with the made-up log."""
    import home_agent
    helper_questions.data()
    start()
    for file in engines.activity.folder.glob("*.jsonl"):  # nothing in it is private
        file.write_text("".join(json.dumps({**json.loads(line), "sensitive": False}) + "\n" for line in file.read_text(encoding="utf-8").splitlines()), encoding="utf-8")
    build = helper.Helper.build
    engines.looking = SimpleNamespace(asked=None, step_aside=lambda: None, tools=lambda: ())
    home_settings.change({"clock": 12})
    engines.apply_settings = lambda: None

    def ask(text, person="Alex", agent=None):
        if agent is None:
            agent = server.Engines.build(engines, None, memory=None)
            agent.person = person
        engines.helper.build = lambda chat, hearing=None: build(engines.helper, chat, hearing)
        used = []

        async def go():
            engines.agent_lock = asyncio.Lock()
            said = ""
            async for e in engines.ask(text, threading.Event(), True, "Office", agent):
                said += e.get("data", "")
                for part in e.get("message", {}).get("content", []) if isinstance(e.get("message"), dict) else []:
                    if "toolUse" in part:
                        used.append(part["toolUse"]["name"])
            return said.strip()
        began = time.monotonic()
        said = asyncio.run(go())
        return said, used, time.monotonic() - began, agent

    checks = [
        ("Why did my morning briefing take so long?", "Alex", lambda s, u: "setup_help" in u and any(w in s.lower() for w in ("email", "summar", "weather"))),
        ("Is everything working?", "Alex", lambda s, u: "setup_help" in u and "bedroom" in s.lower()),
        ("Use the 24-hour clock from now on", "Alex", lambda s, u: "setup_help" in u and s.endswith("Shall I do it?") and "24-hour" in s),
        ("Think a bit longer before you answer me", "Alex", lambda s, u: "setup_help" in u and s.endswith("Shall I do it?") and "Thinking" in s),
        ("Use the 24-hour clock from now on", None, lambda s, u: "Shall I" not in s and any(w in s.lower() for w in ("profile", "settings page"))),
        ("How do you decide which Echo answers when two hear me?", "Alex", lambda s, u: "setup_help" in u and any(w in s.lower() for w in ("near", "loud", "close", "clear"))),
        ("Turn on the gym lights", "Alex", lambda s, u: "setup_help" not in u),
        ("What's the capital of France?", "Alex", lambda s, u: "setup_help" not in u and "Paris" in s),
        ("Make a routine called movie time. When I say movie time, turn off the gym lights.", "Alex", lambda s, u: "change_routine" in u and "setup_help" not in u),
    ]
    for text, person, right in checks:
        said, used, took, _ = ask(text, person)
        report(f"{text} ({person or 'unknown voice'}, {took:.0f} s)", right(said, used) and "Apply" not in said and " card" not in said, f"{used} {said!r}")
    said, used, took, agent = ask("Set your clock to the 24-hour one")
    after = ask("Yes", agent=agent)[0]
    report("yes, with the real one", after == "Done." and json.loads(home_settings.FILE.read_text())["clock"] == 24, (said, after))


if __name__ == "__main__":
    if sys.argv[1:2] == ["model"]:
        the_model()
    else:
        for test in (changes, ears, trouble):
            test()
    print(f"\n{t.failures} failed")
    sys.exit(t.failures > 0)
