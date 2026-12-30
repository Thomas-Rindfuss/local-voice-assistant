"""Test the quick command rules with made-up devices. Needs no model and touches nothing real.

    python tests/test_quick.py
"""

import asyncio
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent / "agent")]

import fake_hue
import fans
import hue
import kasa
import quick
import tasks
import timers

TEMP = Path(tempfile.mkdtemp(prefix="quick-test-"))
tasks.FOLDER = TEMP / "assistant"
timers.FILE = TEMP / "timers.json"
home = fake_hue.install()
hue.ONE_ROOM = "Kitchen"
home.kasa.found = {k: {"address": k, "id": k, "name": n, "on": False, "brightness": b} for k, n, b in (
    ("tv", "TV lights", 40), ("gym", "Gym lights", 40), ("play", "Playroom lights", 40), ("bed", "Bedroom lights", 40),
    ("plug", "24v transformer plug", None))}
SPEEDS = {"1": {"code": "switch", "type": "Boolean", "values": {}}, "3": {"code": "fan_speed", "type": "Integer", "values": {"min": 1, "max": 3}},
          "9": {"code": "light", "type": "Boolean", "values": {}}}
FANS = [{"id": "f1", "name": "Bedroom Fan", "key": "x", "controls": SPEEDS}, {"id": "f2", "name": "Office Fan", "key": "x", "controls": SPEEDS}]
fans.load = lambda: FANS
failures = 0


def report(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {'' if ok else detail}", flush=True)


q = quick.Quick(TEMP)
q.refresh()
D = {d.id: d for d in q.names.devices}
KITCHEN, GYM, PLAY, TV, BED = "hue Kitchen", "gym", "play", "tv", "bed"
MODEL = None


def read(text, last=(), short=True):
    actions = quick.parse(text, q.names, [D[i] for i in last] or None, short)
    return actions and {(a[1].id, *a[2:]) if a[0] == "device" else a for a in actions}


def on(*ids): return {(i, "on", None) for i in ids}
def off(*ids): return {(i, "off", None) for i in ids}
def at(n, *ids): return {(i, "level", n) for i in ids}
def fan(value, *ids): return {(i, "speed", value) for i in ids}
def timer(n, label=""): return {("timer", n, label)}


LIGHTS = (KITCHEN, GYM, PLAY, TV, BED)
SENTENCES = [
    # from real use
    ("Set kitchen to ten percent.", at(10, KITCHEN)),
    ("said Kitchen to 100", at(100, KITCHEN)),
    ("Turn on the gym lights and the playroom lights, set them both to 50%.", at(50, GYM, PLAY)),
    ("Turn them off again.", off(GYM, PLAY), (GYM, PLAY)),
    ("Yeah, turn them back on.", on(TV), (TV,)),
    ("Set them back to sixty percent, please.", at(60, KITCHEN), (KITCHEN,)),
    ("When did Safeway close?", MODEL),
    # on and off
    ("Turn on the kitchen lights", on(KITCHEN)), ("Turn the kitchen lights off.", off(KITCHEN)),
    ("Hey Jarvis, could you turn on the gym lights please?", on(GYM)), ("Turn on the jim lights", on(GYM)),
    ("Switch off the bedroom fan", off("f1")), ("Shut off the office fan", off("f2")), ("Turn off the play room lights", off(PLAY)),
    ("Turn on the lights in the gym", on(GYM)), ("Turn off the gym's lights", off(GYM)), ("Turn off all the lights", off(*LIGHTS)),
    ("Turn off all of the lights", off(*LIGHTS)), ("Turn off all the gym lights", off(GYM)),
    ("Turn on the bedroom fan light", on("f1 light")), ("Turn off the light on the bedroom fan", off("f1 light")),
    ("Turn on the 24 volt transformer plug", on("plug")), ("Turn on the 24V transformer", on("plug")),
    ("Turn on the down lights", on(KITCHEN)), ("Turn off the kitchen downlights", off(KITCHEN)), ("Turn off the gym", off(GYM)),
    ("Gym lights off", off(GYM)), ("Turn on the TV lights", on(TV)), ("Turn off the bedroom lights", off(BED)),
    # levels
    ("Set the gym lights to fifty five percent", at(55, GYM)), ("Dim the bedroom lights to 5%", at(5, BED)),
    ("Turn the kitchen up to 80", at(80, KITCHEN)), ("Turn on the gym lights to 50 percent", at(50, GYM)),
    ("Turn on the gym lights at 30 percent", at(30, GYM)), ("Set the kitchen to a hundred percent", at(100, KITCHEN)),
    ("Set the kitchen to one hundred", at(100, KITCHEN)), ("Set the bedroom to 50 percent", at(50, BED)), ("Gym lights 50 percent", at(50, GYM)),
    ("Set the gym to half", at(50, GYM)), ("Set the gym lights to full brightness", at(100, GYM)), ("Set kitchen to 0 percent", off(KITCHEN)),
    ("Set all the lights to 20 percent", at(20, *LIGHTS)), ("Set the playroom lights to 50 percent brightness", at(50, PLAY)),
    ("Dim the kitchen", {(KITCHEN, "change", -25)}), ("Make the gym lights brighter", {(GYM, "change", 25)}),
    ("Turn down the kitchen lights", {(KITCHEN, "change", -25)}),
    # how speech to text sometimes writes it
    ("Set kitchen to sixty per cent", at(60, KITCHEN)), ("Set the bedroom plan to medium", fan("medium", "f1")),
    ("What's the plan for the bedroom", MODEL), ("Set the plan", MODEL),
    # a room and a number is its lights: there are no separate temperatures for rooms
    ("Set the bedroom to 70", at(70, BED)), ("Set the gym to seventy", at(70, GYM)), ("Set the kitchen to 70", at(70, KITCHEN)),
    ("Set the bedroom to 70 degrees", MODEL), ("Set the house to 70", MODEL), ("Set the thermostat to 70", MODEL),
    # fans
    ("Set the bedroom fan to medium", fan("medium", "f1")), ("Turn the office fan to high", fan("high", "f2")),
    ("Set the bedroom fan to speed two", fan("2", "f1")), ("Set the bedroom fan to 3", fan("3", "f1")), ("Set the bedroom fan to 50 percent", fan("50%", "f1")),
    ("Turn the bedroom fan on low", fan("low", "f1")), ("Set the bedroom fan to 0 percent", off("f1")), ("Bedroom and office fans off", off("f1", "f2")),
    ("Set the bedroom fan to max", fan("max", "f1")), ("Turn on the bedroom fan and set it to high", fan("high", "f1")),
    # timers and the clock
    ("Set a timer for five minutes", timer(300)), ("Set a 10 minute pasta timer", timer(600, "pasta")), ("Set a timer for 2.5 minutes", timer(150)),
    ("Set a timer for an hour and a half", timer(5400)), ("Set a timer for two and a half minutes", timer(150)), ("Start a half hour timer", MODEL),
    ("Set a timer for half an hour", timer(1800)), ("Set a pizza timer for 1 hour 20 minutes", timer(4800, "pizza")),
    ("Set a 10 minute timer for the eggs", timer(600, "eggs")), ("Ten minute timer", timer(600)),
    ("Cancel the timer", {("cancel", "one", None, "")}), ("Cancel all timers", {("cancel", "all", None, "")}),
    ("Cancel the pasta timer", {("cancel", "one", None, "pasta")}), ("Cancel the 10 minute timer", {("cancel", "one", 600, "")}),
    ("How much time is left on the pasta timer?", {("left", "one", None, "pasta")}), ("How long is left?", {("left", "one", None, "")}),
    ("What time is it?", {("time",)}), ("What's the time", {("time",)}), ("What day is it?", {("date",)}), ("What's the date today?", {("date",)}),
    # several at once
    ("Set kitchen to 50% and turn off bedroom lights", at(50, KITCHEN) | off(BED)),
    ("Turn on the kitchen and turn off the gym", on(KITCHEN) | off(GYM)), ("Turn off the kitchen and the gym lights", off(KITCHEN, GYM)),
    ("Turn off the kitchen, gym and playroom lights", off(KITCHEN, GYM, PLAY)), ("Set the kitchen to 50 and the gym to 20", at(50, KITCHEN) | at(20, GYM)),
    ("Turn on the gym lights. Set them to 50.", at(50, GYM)), ("Turn the kitchen off and the gym on", off(KITCHEN) | on(GYM)),
    ("Set a timer for 10 minutes and 30 seconds and turn off the gym", timer(630) | off(GYM)),
    ("Turn on the kitchen, then set the bedroom fan to low, and turn off the TV lights", on(KITCHEN) | fan("low", "f1") | off(TV)),
    ("Turn off the bedroom and gym lights", off(BED, GYM)), ("Turn on all the lights and set the kitchen to 20", on(GYM, PLAY, TV, BED) | at(20, KITCHEN)),
    # must go to the model
    ("Turn off all the lights and set the kitchen to 20", MODEL), ("Turn on the kitchen and the gym to 50 percent", MODEL),
    ("Set the bedroom and the office fan to 50 percent", MODEL), ("Turn off the gym lights and lock the front door", MODEL),
    ("Turn on the gym and turn off the gym", MODEL), ("Turn off the TV", MODEL), ("Turn off the TV and the gym lights", MODEL),
    ("Turn off the bedroom", MODEL), ("Turn off the office", MODEL), ("Turn on the gym lights at 7", MODEL), ("Turn on the gym lights at 7 pm", MODEL),
    ("Turn the gym down by 20 percent", MODEL), ("Turn the gym up 20 percent", MODEL), ("Turn down lights to 20 percent", MODEL),
    ("Set the 24 volt transformer to 50 percent", MODEL), ("Set the bedroom fan light to 50 percent", MODEL), ("Don't turn off the gym lights", MODEL),
    ("Turn off the gym lights in ten minutes", MODEL), ("Turn on the kitchen lights if it's dark", MODEL), ("Turn off everything except the kitchen", MODEL),
    ("Turn off everything", MODEL), ("Turn off the lights", MODEL), ("Make the kitchen blue", MODEL), ("Turn on the garage lights", MODEL),
    ("Turn off the gym lights, no, the playroom lights", MODEL), ("Turn off the gym lights uh kitchen lights", MODEL), ("Set the kitchen to 50, 60", MODEL),
    ("Set the kitchen to twenty, five", MODEL), ("Set the gym to 150 percent", MODEL), ("Set the bedroom fan to 5", MODEL), ("Dim the bedroom fan", MODEL),
    ("Set the bedroom fan timer for 30 minutes", MODEL), ("Set a timer for 10 minutes and 5 minutes", MODEL), ("Set a timer", MODEL),
    ("Remind me to turn off the gym lights", MODEL), ("Are the gym lights on?", MODEL), ("Gym lights on?", MODEL), ("Set the gym lights to low", MODEL),
    ("Turn them off", MODEL), ("Set it to 10", MODEL, (GYM,)), ("Turn it off", MODEL, (GYM, PLAY)), ("Set them both to 50 percent", MODEL, (GYM,)),
    ("Set a timer for 5 minutes and turn it off", MODEL, (GYM,)), ("What time does Safeway close?", MODEL), ("How long is the Nile?", MODEL),
    ("What time is it in London?", MODEL), ("I turned on the gym lights", MODEL), ("Did you turn on the gym lights?", MODEL), ("", MODEL), ("Turn on", MODEL),
    ("Turn off the gym lights and", off(GYM)), ("Set the kitchen to 50.5 percent", MODEL), ("Turn on the gym lights for an hour", MODEL),
]


def understanding():
    for text, wanted, *last in SENTENCES:
        got = read(text, last[0] if last else ())
        report(text or "(nothing)", got == (wanted or None), f"\n      got {got}\n   wanted {wanted}")
    for text in ("Gym lights off", "Kitchen to 50 percent", "Ten minute timer"):
        report(f"without the wake word: {text}", read(text, short=False) is None)
    report("without the wake word: turn on the gym lights", read("turn on the gym lights", short=False) == on(GYM))
    said = q.names.spoken()
    hue.ONE_ROOM = ""
    fake_hue.GROUPS["9"] = {"name": "Downstairs", "type": "Zone", "lights": ["1", "3"]}
    z = quick.Quick(TEMP)
    z.refresh()
    named = {d.name for d in z.names.everything()}
    report("all the lights: rooms and loose lights, no zones", {"Kitchen lights", "Office lights", "Porch"} <= named and "Downstairs lights" not in named, named)
    report("a zone on its own", len(z.plan("Turn on the downstairs lights", True) or []) == 1)
    report("a zone and a room go to the model", z.plan("Dim the kitchen and the downstairs lights", True) is None)
    del fake_hue.GROUPS["9"]
    hue.ONE_ROOM = "Kitchen"
    report("names for speech to text", {"gym lights", "gym", "TV lights", "playroom", "kitchen lights", "24 volt transformer plug"} <= set(said)
           and said.index("bedroom fan light" if "bedroom fan light" in said else "bedroom Fan light") < said.index("bedroom"), said)
    told = []
    quick.Quick(TEMP, told.append).refresh()
    report("speech to text is told the names", told == [said], told)
    q.names = quick.Names([*D.values(), quick.Device("gym2", "light", "Gym lights", "Gym lights")])
    report("two devices with one name go to the model", read("turn on the gym lights") is None)
    q.names = quick.Names(D.values())
    longest = max((_timed(t[0]), t[0]) for t in SENTENCES)
    report("understands within 50 ms", longest[0] < 0.05, longest)
    worst = _timed("turn on the gym lights, " * 40)
    report("a long ramble doesn't hold it up", worst < 0.5, worst)


def _timed(text):
    began = time.perf_counter()
    quick.parse(text, q.names)
    return time.perf_counter() - began


def do(text):
    plan = q.plan(text, True)
    return (None, None) if plan is None else q.run(plan)


def doing():
    calls, said = do("Set kitchen to 50% and turn off bedroom lights")
    report("two commands: done", home.lights["1"]["state"]["bri"] == 127 and not home.kasa.found["bed"]["on"], said)
    report("two commands: says both", said == "Bedroom lights off, kitchen lights at 50 percent.", said)
    report("\"them\" is unclear after different orders", do("Turn them off") == (None, None))

    calls, said = do("Turn on the gym and playroom lights")
    report("two lights on", home.kasa.found["gym"]["on"] and home.kasa.found["play"]["on"] and said == "Gym lights and playroom lights on.", said)
    calls, said = do("Set them to 30 percent")
    report("\"them\" is the last lights", home.kasa.found["gym"]["brightness"] == 30 and home.kasa.found["play"]["brightness"] == 30, said)
    calls, said = do("Dim the gym")
    report("dimmer", home.kasa.found["gym"]["brightness"] == 5 and said == "Gym lights dimmer.", f"{home.kasa.found['gym']} {said}")
    calls, said = do("Turn on the TV lights")
    report("TV keeps its capitals", said == "TV lights on.", said)

    calls, said = do("Set the bedroom fan to medium")
    report("fan speed", home.fan.now["1"] and home.fan.now["3"] == 2 and said == "Bedroom Fan on medium." or said == "Bedroom fan on medium.", said)
    home.fan.listens = False
    calls, said = do("Turn off the bedroom fan")
    report("a fan that doesn't confirm isn't called done", "didn't confirm" in said, said)
    home.fan.listens = True

    # One of two can't be reached.
    real = kasa.read
    kasa.read = lambda a: None if a == "bed" else real(a)
    calls, said = do("Set kitchen to 40% and turn off bedroom lights")
    report("says which one failed", said == "Kitchen lights at 40 percent, but I can't reach the bedroom lights.", said)
    report("and does the other", home.lights["1"]["state"]["bri"] == 102)
    kasa.read = lambda a: {**real(a), "id": "someone else"}
    before = dict(home.kasa.found["gym"])
    calls, said = do("Turn off the gym lights")
    report("an address now used by another device is left alone", home.kasa.found["gym"] == before and "can't reach" in said, said)
    kasa.read = real

    # Timers
    timers._save([])
    calls, said = do("Set a 10 minute pasta timer")
    report("timer started", said == "10 minute pasta timer started." and timers.load()[0]["seconds"] == 600, said)
    report("after a timer, \"turn it off\" isn't a light", do("Turn it off") == (None, None))
    calls, said = do("How long is left?")
    report("time left", said in ("10 minutes left.", "9 minutes and 59 seconds left."), said)
    timers._add({"kind": "timer", "text": "", "seconds": 300, "at": time.time() + 250, "repeat": ""})
    report("several timers: the model asks which", do("Cancel the timer") == (None, None) and len(timers.load()) == 2)
    items = timers.load()
    items[1]["at"] = time.time() + 10 * 60 + 3  # "10 minutes" now also describes what is left on the other one
    timers._save(items)
    calls, said = do("Cancel the 10 minute timer")
    report("cancels by its own length", [t["seconds"] for t in timers.load()] == [300] and said == "10 minute pasta timer cancelled.", said)
    q.announced("timer")
    calls, said = do("Stop the timer")
    report("just after one rang, the other keeps running", said == "Okay." and len(timers.load()) == 1, said)
    q.rang_at = -1000
    calls, said = do("Cancel the timer")
    report("later it cancels the one left", not timers.load() and said == "5 minute timer cancelled.", said)
    calls, said = do("Cancel the timer")
    report("no timers", said == "There are no timers running.", said)
    report("time left with no timers goes to the model", do("How long is left?") == (None, None))
    calls, said = do("What time is it?")
    report("the time", said.startswith("It's ") and said.endswith("M."), said)

    # What "them" means after the model did something
    q.used_by_model([("set_lights", {"where": "gym", "on": True}, "Done: Gym lights set to on.")], "Done.")
    report("\"them\" after the model changed a light", read_last("Turn them off") == off(GYM))
    q.used_by_model([("set_lights", {"where": "gym"}, "Done: Gym lights")], "How bright should the playroom be?")
    report("not after the model asked something", read_last("Turn them off") is None)
    q.used_by_model([("web_search", {}, "News")], "Here's the news.")
    report("not after a web search", read_last("Turn them off") is None)
    do("Turn on the gym lights")
    q.heard_by("Bedroom")
    report("\"undo that\" to another Echo isn't about this one", q.plan("Undo that", True) is None and q.plan("Turn it off", True) is None)
    do("Turn on the gym lights")
    q.heard_by("Bedroom")
    report("but to the same Echo it is", q.plan("Undo that", True) is not None)
    q.heard_by("")
    q.used_by_model([("set_fan", {"which": "bedroom", "on": True}, "Done: Bedroom Fan set to on.")], "Done.")
    report("a fan the model started", read_last("Turn it off") == off("f1"))


def lit(*names):
    """Which Kasa lights are on, with their level."""
    return {k: d["brightness"] for k, d in home.kasa.found.items() if d["on"]}


def reset(**on):
    for k, d in home.kasa.found.items():
        d["on"] = k in on
        if k in on:
            d["brightness"] = on[k]
    for i in ("1", "2"):
        home.lights[i]["state"].update(on=True, bri=51, ct=300, colormode="ct")
    home.fan.now.update({"1": False, "3": 1, "9": False})
    home.fan.listens = True
    q.remember([])


def following_on():
    """Each is a conversation: what is said, then what must be on. None: the last sentence must go to the model."""
    for talk, wanted in (
        # the same for another one
        (("Turn on the gym lights", "And the bedroom as well."), {"gym": 40, "bed": 40}),
        (("Set the gym to 30 percent", "and the playroom"), {"gym": 30, "play": 30}),
        (("Set the gym to 30 percent", "The bedroom too"), {"gym": 30, "bed": 30}),
        (("Set the gym to 30 percent", "And the playroom and the TV lights"), {"gym": 30, "play": 30, "tv": 30}),
        (("Set the gym to 30 percent", "Do the same for the playroom"), {"gym": 30, "play": 30}),
        (("Set the gym to 30 percent", "And the playroom to 20 percent"), {"gym": 30, "play": 20}),
        (("Turn on the gym lights", "And the playroom", "Turn them off"), {}),
        (("Turn on the gym lights", "And turn on the playroom lights too"), {"gym": 40, "play": 40}),
        # the wrong one
        (("Turn on the gym lights", "No, the bedroom."), {"bed": 40}),
        (("Turn on the gym lights", "No the bedroom"), {"bed": 40}),
        (("Turn on the gym lights", "No, I meant the bedroom lights"), {"bed": 40}),
        (("Turn on the gym lights", "I meant the playroom"), {"play": 40}),
        (("Turn on the gym lights", "Not the gym, the bedroom"), {"bed": 40}),
        (("Turn on the gym lights", "The playroom instead"), {"play": 40}),
        (("Turn on the gym lights", "Oh no, sorry, the playroom"), {"play": 40}),
        (("Turn on the gym lights", "No, turn on the playroom lights"), {"play": 40}),
        (("Set the gym to 70", "No, the bedroom"), {"bed": 70}),
        (("Turn on the gym lights", "No, the bedroom", "No, the playroom"), {"play": 40}),
        (("Turn on the gym lights", "And the bedroom", "No, the playroom"), {"gym": 40, "play": 40}),
        (("Turn on the gym and playroom lights", "No, not the gym"), {"play": 40}),
        (("Turn on the gym and playroom lights", "No, not the gym, the bedroom"), {"play": 40, "bed": 40}),
        (("Turn on the gym lights", "No, the bedroom", "Turn it off"), {}),
        # the wrong amount, and undo
        (("Set the gym to 70", "No, 30 percent"), {"gym": 30}),
        (("Set the gym to 70", "I said 30"), {"gym": 30}),
        (("Turn on the gym lights", "Undo that"), {}),
        (("Turn on the gym lights", "Put it back how it was"), {}),
        (("Turn on the gym and playroom lights and set the TV lights to 10", "Undo that"), {}),
        # not clearly about the last change
        (("Turn on the gym lights", "And the bedroom?"), None), (("Turn on the gym lights", "The bedroom"), None),
        (("Turn on the gym lights", "No"), None), (("Turn on the gym lights", "No, the other one"), None),
        (("Turn on the gym lights", "No, the garage"), None), (("Turn on the gym lights", "No, the gym"), None),
        (("Turn on the gym lights", "No, turn off the bedroom lights"), None), (("Turn on the gym lights", "No, not the bedroom"), None),
        (("Turn on the gym lights", "No, 30 percent"), None), (("Turn on the gym lights", "And the office"), None),
        (("Turn on the gym lights", "No, the bedroom is fine"), None), (("Turn on the gym lights", "And the bedroom is too hot"), None),
        (("Turn on the gym lights", "And what about the weather"), None), (("Turn on the gym lights", "No, leave the bedroom"), None),
        (("Turn on the gym lights", "Set a timer for 5 minutes", "No, the bedroom"), None), (("No, the bedroom",), None),
        (("And the bedroom as well",), None), (("Undo that",), None), (("Turn on the gym lights", "Undo that", "Undo that"), None),
        (("Set the gym to 70 and turn on the playroom", "And the bedroom"), None),
    ):
        reset()
        for k in ("gym", "play", "tv", "bed"):
            home.kasa.found[k]["brightness"] = 40
        *before, final = talk
        for text in before:
            assert do(text)[1], text
        held = lit()
        said = do(final)[1]
        report(" / ".join(talk), (said is None and lit() == held) if wanted is None else (said and lit() == wanted), f"\n      {said!r} {lit()}")

    reset(gym=15)
    do("Set the gym to 90 percent")
    said = do("No, the bedroom")[1]
    report("the wrong one goes back to its own level", lit() == {"gym": 15, "bed": 90} and said == "Bedroom lights at 90 percent, gym lights back at 15 percent.", said)
    reset()
    do("Set the kitchen to 80 percent")
    said = do("No, the gym")[1]
    state = home.lights["1"]["state"]
    report("the kitchen goes back to its level and shade", state["bri"] == 51 and state["on"] and lit() == {"gym": 80}, f"{said} {state}")
    reset()
    home.lights["1"]["state"].update(on=False)
    do("Set the kitchen to 80 percent")
    said = do("Undo that")[1]
    report("each kitchen light goes back to its own state", not home.lights["1"]["state"]["on"] and home.lights["2"]["state"]["on"] and "back how they were" in str(said), said)

    reset()
    do("Set the bedroom fan to high")
    said = do("Undo that")[1]
    report("a fan that was off goes back to off", not home.fan.now["1"] and said == "Bedroom fan back off." or said == "Bedroom Fan back off.", said)
    reset()
    do("Turn on the bedroom fan")
    plan = q.plan("And the office", True)
    report("after a fan, a bare room means its fan", plan and [(a[1].id, a[2]) for a in plan if a[0] == "device"] == [("f2", "on")], plan)

    reset()
    do("Turn on the gym lights")
    real = kasa.read
    kasa.read = lambda a: None if a == "gym" else real(a)
    said = do("No, the bedroom")[1]
    kasa.read = real
    report("says so if it can't put the wrong one back", said == "Bedroom lights on, but I can't reach the gym lights.", said)

    reset()
    do("Turn on the gym lights")
    q.last_at -= 121
    report("after two minutes it's forgotten", do("No, the bedroom")[1] is None and do("And the bedroom")[1] is None)
    reset()
    do("Turn on the gym lights")
    q.announced("timer")
    report("and after a timer rings", do("No, the bedroom")[1] is None)

    # The model did it, and a rule follows on
    import lights
    reset(gym=20)
    q.begin()
    result = lights.set_lights(where="gym", brightness=60)
    q.used_by_model([("set_lights", {"where": "gym", "brightness": 60}, result)], "Done.")
    said = do("No, the playroom")[1]
    report("corrects something the model did", lit() == {"gym": 20, "play": 60}, f"{said} {lit()}")
    q.begin()
    result = lights.set_lights(where="kitchen", color="candlelight")
    q.used_by_model([("set_lights", {"where": "kitchen", "color": "candlelight"}, result)], "Done.")
    report("a colour isn't repeated by rule", do("And the gym")[1] is None)
    said = do("Undo that")[1]
    report("but can be undone", home.lights["1"]["state"]["bri"] == 51 and said and "back" in said and home.sent[-1][1].get("ct") == 300, f"{said} {home.sent[-2:]}")


def read_last(text):
    return read(text, [d.id for d in q.last or ()])


class FakeAgent:
    """Stands in for the model: says which requests reached it."""

    def __init__(self):
        self.messages, self.asked, self.trimmed, self.saved = [], [], 0, 0
        self.conversation_manager = SimpleNamespace(apply_management=self.trim)
        self._session_manager = SimpleNamespace(save_snapshot=self.save)

    def trim(self, agent):
        self.trimmed += 1

    async def save(self, agent, is_latest):
        self.saved += 1

    async def stream_async(self, text, cancel_signal=None):
        self.asked.append(text)
        yield {"data": "From the model. "}


async def fitting_in():
    import server

    engines = server.Engines.__new__(server.Engines)
    engines.agent, engines.quick, engines.routines, engines.who = FakeAgent(), q, None, None
    engines.remember = lambda *given: server.Engines.remember(engines, *given)
    engines.keep = lambda *exchange: server.Engines.keep(engines, *exchange)

    async def ask(text, stop=None, **more):
        return [e async for e in server.Engines.ask(engines, text, stop or threading.Event(), **more)]

    events = await ask("Turn off the gym lights")
    agent = engines.agent
    report("a rule answers without the model", not agent.asked and any(e.get("data", "").startswith("Gym lights off.") for e in events), events)
    roles = [m["role"] for m in agent.messages]
    uses = [c["toolUse"]["toolUseId"] for m in agent.messages for c in m["content"] if "toolUse" in c]
    results = [c["toolResult"]["toolUseId"] for m in agent.messages for c in m["content"] if "toolResult" in c]
    report("the conversation remembers it", roles == ["user", "assistant", "user", "assistant"] and uses == results and len(uses) == 1, agent.messages)
    report("and it is saved", agent.trimmed == 1 and agent.saved == 1)
    await ask("Tell me a joke")
    report("anything else reaches the model", agent.asked == ["Tell me a joke"])

    stop, home.kasa.found["gym"]["on"] = threading.Event(), True
    stop.set()
    await ask("Turn off the gym lights", stop)
    report("stopped before it began: nothing happens", home.kasa.found["gym"]["on"])

    agent.messages = [{"role": "user", "content": [{"text": "x"}]}, {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t", "name": "n", "input": {}}}]}]
    await ask("Turn off the gym lights")
    roles = [m["role"] for m in agent.messages]
    report("follows an interrupted request cleanly", roles == ["user", "assistant"] * 4, roles)

    lines = q.file.read_text(encoding="utf-8").splitlines()
    report("the record keeps device requests only", any('"heard": "Turn off the gym lights"' in l for l in lines) and "joke" not in "".join(lines), lines)


understanding()
doing()
following_on()
asyncio.run(fitting_in())
print(f"{failures} failed")
sys.exit(bool(failures))
