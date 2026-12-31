"""Simple spoken commands, understood by rules instead of the model: quicker, and they work without it.

parse() turns a whole sentence into things to do, or gives None, and then the model gets it. It never guesses: every
word has to fit a rule, every device has to be a known name, and if a sentence can be read in two ways, it goes to the
model. Quick does those things and remembers the last change for a short while: "them", "and the bedroom as well",
"no, the bedroom" and "undo that" all refer to it.

Off switch: set MUSE_QUICK=0.
"""

import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from itertools import product

import fans
import hue
import journal
import kasa
import task_tools
import timers

log = logging.getLogger("voice.quick")
REFRESH_S = 600  # how often to look at which devices there are
REMEMBER_S = 120  # how long "them" means the last devices
RANG_S = 60  # how long "stop the timer" means the one that just rang
STEP = 25  # percent, for "dim" and "brighter"
MAX_COMMANDS = 5
LOG_LINES = 2000
MISSED_LINES = 5000


# ---- words ----

SMALL = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())}
TENS = {w: n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SOUNDS_LIKE = {"jim": "gym", "jims": "gym", "gyms": "gym", "plan": "fan", "plans": "fans"}  # what speech to text makes of the names
START = re.compile(
    r"^(hey jarvis|jarvis|hey|oh|okay|ok|yeah|yes|yep|um|uh|so|and|now|then|also|alright|please|go ahead &|go ahead|&|"
    r"(can|could|would|will) you|i want you to|i would like you to)( |$)")
END = re.compile(r"(^| )(please|now|again|for me|thanks|thank you|will you|jarvis|as well|too|&)$")
ASKED = re.compile(r"\b(can|could|would|will) you\b")


def _numbers(words: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(words):
        word, value = words[i], None
        if word in TENS:
            value = TENS[word] * 10
            if i + 1 < len(words) and 0 < SMALL.get(words[i + 1], 0) < 10:
                i += 1
                value += SMALL[words[i]]
        elif word in SMALL:
            value = SMALL[word]
        if word == "hundred":  # "a hundred", "one hundred", "one hundred and twenty" is left to the model
            before = out.pop() if out and (out[-1] == "a" or out[-1].isdigit()) else "a"
            value = 100 * (1 if before == "a" else int(before))
        out.append(word if value is None else str(value))
        i += 1
    return out


def tidy(text: str) -> tuple[str, bool]:
    """Plain lower-case words with digits, "&" between parts and "|" where a new command must start. And: a question?"""
    text = text.lower().replace("’", "'").replace("%", " percent ").replace("-", " ").replace("per cent", "percent")
    text = re.sub(r"\b(what|how|that|it)'?s\b(?! light)", r"\1 is", text)
    text = re.sub(r"'s\b", "", text).replace("'", "")
    text = re.sub(r"\b(\d+) ?(v|volts?)\b", r"\1 volt", text)
    question = text.rstrip().endswith("?")
    words = re.findall(r"\d+(?:[.:]\d+)*|[a-z]+|[,.;!?]|\S", text)
    words = ["&" if w in (",", ".", ";", "!", "?", "and") else "|" if w in ("then", "also") else w for w in _numbers(words)]
    text = " ".join(SOUNDS_LIKE.get(w, w) for w in words)
    text = re.sub(r"[&|]( [&|])+", lambda m: "|" if "|" in m[0] else "&", text).strip("&| ")
    asked = bool(ASKED.search(text))
    return _trim(text), question and not asked


def _trim(text: str) -> str:
    before = None
    while before != text:
        before, text = text, END.sub("", START.sub("", text.strip())).strip()
    # "turn them back on", "set it back to 50"
    return re.sub(r"\bback (?=(on|off|to|up|down)\b)", "", text)


# ---- devices ----

@dataclass(frozen=True)
class Device:
    id: str
    kind: str  # "light", "plug", "fan" or "fan light"
    name: str  # as said back
    where: str  # what the tool calls it
    speeds: int = 0
    zone: bool = False  # a Hue zone: its lights are in rooms as well


class Names:
    """Which words mean which device."""

    def __init__(self, devices=()):
        self.devices, self.full, self.bare, self.words = list(devices), {}, {}, set()
        for d in self.devices:
            plain = tidy(d.where)[0]
            base = re.sub(r" (lights?|lamps?|fans?|plugs?)$", "", plain)
            self.words |= set(plain.split()) - {"on", "off", "the"}
            if d.kind == "light":
                names = {plain, f"{base} light"}
                if hue.ONE_ROOM and d.where == hue.ONE_ROOM:
                    names |= {f"{base} down light", f"{base} downlight", "hue light", "downlight", "the down light"}
                if base != "tv":  # "turn off the TV" isn't about its lights
                    self.bare.setdefault(self._key(base), []).append(d)
            elif d.kind == "fan":
                names = {plain, f"{base} fan", f"{base} ceiling fan"}
                self.bare.setdefault(self._key(base), []).append(d)
            elif d.kind == "fan light":
                names = {f"{base} fan light", f"light on {base} fan", f"light in {base} fan", f"{base} fan lamp"}
            else:
                names = {plain, f"{base} plug"} | ({base} if " " in base else set())  # but not a bare "kitchen"
            for name in {self._key(n) for n in names}:
                # Two devices with one name: leave it to the model to ask.
                self.full[name] = None if name in self.full and self.full[name] != d else d

    @staticmethod
    def _key(text):
        text = text if text == "the down light" else re.sub(r"\b(the|my|our) ", "", text + " ").strip()
        return re.sub(r"(light|lamp|fan|plug)s\b", r"\1", text).replace(" ", "")

    def spoken(self) -> list[str]:
        """The names as people say them, for speech to text to favour when it hears something close."""
        names = [re.sub(r"(\d+)v\b", r"\1 volt", _inside(d.name)) for d in self.devices]  # "gym lights", "bedroom fan light"
        rooms = [re.sub(r" (lights?|lamps?|fans?|plugs?)$", "", n, flags=re.I) for n, d in zip(names, self.devices)
                 if d.kind in ("light", "fan")]
        return list(dict.fromkeys(sorted(names, key=len, reverse=True) + rooms))

    def everything(self):
        return [d for d in self.devices if d.kind == "light" and not d.zone]

    def find(self, text: str, level=False, like="") -> list[Device] | None:
        """The devices in "the gym and playroom lights", or None unless every one is certain.

        like: the kind a bare room name must mean, when it follows on from devices of that kind.
        """
        text = re.sub(r"^both( of)? ", "", text)
        items = text.split(" & ")
        if any(not i for i in items):
            return None
        ending = re.search(r"\b(lights?|fans?)$", items[-1])
        found = []
        for item in items:
            if re.fullmatch(r"(all( of)?( the| my| our)?|every) lights?", item):
                found += self.everything() or [None]
                continue
            item = re.sub(r"^all( of)? (the )?(?=.*\blights\b)", "", item)
            if away := re.fullmatch(r"(?:the )?(lights?|fans?) (?:in|for) (?:the |my |our )?(.+)", item):
                item = f"{away[2]} {away[1]}"
            if re.fullmatch(r"(the|my|our) down lights?", item):
                found.append(self.full.get("the down light".replace(" ", "")))
                continue
            key = self._key(item)
            if key in self.full and key != "downlight" or re.fullmatch(r"((the|my|our) )?downlights?", item):
                found.append(self.full.get(key))
                continue
            choices = self.bare.get(key, [])
            if like:
                choices = [d for d in choices if d.kind == like]
                if len(choices) != 1:
                    return None
                found += choices
                continue
            if len(items) > 1 and ending and len(choices) > 1:
                # "bedroom and gym lights" are lights. "bedroom and office fan" could be either, "fans" can't.
                kind = "light" if ending[1].startswith("light") else "fan" if ending[1] == "fans" else ""
                choices = [d for d in choices if d.kind == kind]
            elif len(choices) > 1 and level and len(items) == 1:
                choices = [d for d in choices if d.kind == "light"]  # "set the bedroom to 50 percent"
            if len(choices) != 1 or choices[0].kind == "fan" and not (len(items) > 1 and ending and ending[1] == "fans"):
                return None  # a bare "office" with only a fan is left to the model too
            found += choices
        return None if None in found else list(dict.fromkeys(found))


# ---- understanding ----

PRONOUN = re.compile(r"(both of )?(it|them|those|these|that|both)( both| all)?|(both|all) of them")
SPEEDS = {"low", "medium", "high"}
MOST = {"full", "max", "maximum", "full brightness", "full speed", "full power", "max speed", "maximum speed",
        "maximum brightness", "max brightness", "full blast"}
LEVEL = (r"(?P<level>\d+ percent( brightness| speed)?|\d+|half( brightness)?|(speed )?\d+|(low|medium|high)( speed)?|"
         + "|".join(sorted(MOST, key=len, reverse=True)) + ")")
TURN = "(?:turn|switch)"
SET = "(?:set|put|turn|switch|dim|bring|change|make|adjust|lower|raise)"
SWITCH = [(re.compile(p), on) for p, on in (
    (rf"(?:{TURN}|power|flip) on (?P<d>.+)", "on"), (rf"(?:{TURN}|power|flip|shut) off (?P<d>.+)", "off"),
    (rf"(?:{TURN}|power|flip) (?P<d>.+) on", "on"), (rf"(?:{TURN}|power|flip|shut) (?P<d>.+) off", "off"))]
SWITCH_SHORT = [(re.compile(r"(?P<d>.+) on"), "on"), (re.compile(r"(?P<d>.+) off"), "off")]
SET_LEVEL = [re.compile(p) for p in (
    rf"{SET} (?P<d>.+?)(?: on| up| down)? to {LEVEL}",
    rf"{TURN} (?:on|up|down) (?P<d>.+) to {LEVEL}",
    rf"said (?P<d>.+) to {LEVEL}",  # what speech to text often makes of "set"
    rf"{SET} (?P<d>.+?)(?: on)? at (?=\d+ percent){LEVEL}",
    rf"{TURN} on (?P<d>.+) at (?=\d+ percent){LEVEL}",
    rf"set (?P<d>.+) (?=\d+ percent){LEVEL}",
    rf"(?:{TURN}|set) (?P<d>.+) on (?=low|medium|high|speed){LEVEL}",
    rf"{TURN} on (?P<d>.+) on (?=low|medium|high|speed){LEVEL}")]
SET_SHORT = [re.compile(p) for p in (rf"(?P<d>.+?) to {LEVEL}", rf"(?P<d>.+?)(?: at)? (?=\d+ percent){LEVEL}")]
CHANGE = [(re.compile(p), step) for p, step in (
    (r"dim (?P<d>.+)", -STEP), (r"brighten(?: up)? (?P<d>.+)", STEP), (r"make (?P<d>.+) brighter", STEP),
    (r"make (?P<d>.+) (?:dimmer|darker)", -STEP), (rf"{TURN} up (?P<d>.+)", STEP), (rf"{TURN} down (?P<d>.+)", -STEP),
    (rf"{TURN} (?P<d>.+) up", STEP), (rf"{TURN} (?P<d>.+) down", -STEP))]

UNIT = {"hour": 3600, "minute": 60, "second": 1}
_PART = r"(?:\d+(?:\.\d+)?|an?|half an?)(?: & a half)? (?:hour|minute|second)s?(?: & a half)?"
DURATION = rf"{_PART}(?:(?: &)? {_PART})*"
LABEL = r"(?P<label>[a-z]+(?: [a-z]+)?)"
NOT_LABELS = set("a an the my for to in on off at of and new another second other light lights lamp fan fans plug timer timers "
                 "reminder alarm set start stop cancel all every it them that this turn switch no not hour minute percent "
                 "last first next one up down is".split())
NEW_TIMER = [re.compile(p) for p in (
    rf"(?:(?:set|start|make|create|add|give me) )?(?:an? |the )?(?:{LABEL} )?timer (?:for |of )?(?P<time>{DURATION})",
    rf"(?:(?:set|start|make|create|add|give me) )?(?:a )?(?P<time>{DURATION}) (?:{LABEL} )?timer",
    rf"(?:set|start|make|create|add|give me) (?:a )?(?P<time>{DURATION}) timer (?:for |called )(?:the |my )?{LABEL}",
    rf"(?:set|start|make|create|add) (?:a )?timer (?:for )?(?P<time>{DURATION}) (?:for |called )(?:the |my )?{LABEL}")]
CANCEL = [re.compile(p) for p in (
    rf"(?:cancel|stop|clear|delete|end|turn off|shut off) (?:the |my )?(?:(?P<time>{DURATION}) )?(?:{LABEL} )?timer",
    r"(?:cancel|stop|clear|delete|end|turn off) (?P<all>all)(?: of)?(?: the| my)? timers")]
LEFT = re.compile(
    rf"how (?:much (?:more )?time|long|much longer)(?: is| do i have| does)?(?: left| remaining)?"
    rf"(?: (?:on|for) (?:the |my )?(?:(?P<time>{DURATION}) )?(?:{LABEL} )?timers?)?(?: have)?(?: left)?")
TIME = re.compile(r"what time is it(?: right)?|what is the time|do you have the time|tell me the time|what is the current time")
DATE = re.compile(r"what (?:day|date) is (?:it|today)(?: today)?|what is (?:the|todays|today) (?:date|day)(?: today)?|"
                  r"what is todays? date|what day of the week is it")


def seconds(text: str) -> float | None:
    """The length of "1 hour & 20 minutes" or "an hour & a half", or None if it isn't one length."""
    total, last = 0, 99999
    parts = re.findall(r"(half an?|\d+(?:\.\d+)?|an?)( & a half)? (hour|minute|second)s?( & a half)?", text)
    for number, half, unit, half_after in parts:
        if UNIT[unit] >= last or half and half_after:
            return None  # "10 minutes and 5 minutes" is two timers
        amount = 0.5 if number.startswith("half") else 1 if number in ("a", "an") else float(number)
        last = UNIT[unit]
        total += (amount + 0.5 * bool(half or half_after)) * last
    return total if 1 <= total <= 24 * 3600 else None


def _level(device: Device, text: str) -> tuple | None:
    """What a level means for this device: ("level", 50), ("speed", "medium"), ("off", None), or None if nothing."""
    percent, number = " percent" in text, re.search(r"\d+", text)
    n = int(number[0]) if number else 100 if text in MOST else 50 if text.startswith("half") else None
    if device.kind == "light":
        if n is None or n > 100 or "speed" in text:
            return None
        return ("level", n) if n else ("off", None)
    if device.kind != "fan" or "brightness" in text:
        return None
    if n is None:
        return "speed", text.split()[0]
    if text in MOST:
        return "speed", "max"
    if percent or text.startswith("half"):
        return None if n > 100 else ("speed", f"{n}%") if n else ("off", None)
    return ("speed", str(n)) if 1 <= n <= device.speeds else ("off", None) if n == 0 else None


class _Reader:
    """Reads one sentence. `last` is what "them" means, `short` allows commands without a verb, as in "gym lights off"."""

    def __init__(self, names: Names, last, short: bool):
        self.names, self.last, self.short = names, last, short

    def devices(self, text, before, level=False):
        if not PRONOUN.fullmatch(text):
            return self.names.find(text, level)
        if before is None:
            found = self.last
        else:  # earlier in this sentence: only when there is one thing it can mean
            found = before[0][0] if len(before) == 1 and before[0] and before[0][1] in ("on", "level", "speed") else None
        if not found or "both" in text and len(found) != 2 or text in ("it", "that") and len(found) > 1:
            return None
        return found

    def clause(self, text, before) -> list:
        """Every way to read one command: [(devices, what kind, actions)]."""
        text, short, out = _trim(text), self.short or before is not None, []
        for pattern, on in SWITCH + (SWITCH_SHORT if short else []):
            if (m := pattern.fullmatch(text)) and (found := self.devices(m["d"], before)):
                out.append((found, on, [("device", d, on, None) for d in found]))
        for pattern in SET_LEVEL + (SET_SHORT if short else []):
            if not (m := pattern.fullmatch(text)):
                continue
            if PRONOUN.fullmatch(m["d"]) and before is None and m["level"].isdigit():
                continue  # "set it to 10" may be about anything
            if found := self.devices(m["d"], before, level=True):
                levels = [_level(d, m["level"]) for d in found]
                if None not in levels:
                    out.append((found, "level", [("device", d, *v) for d, v in zip(found, levels)]))
        for pattern, step in CHANGE:
            if (m := pattern.fullmatch(text)) and (found := self.devices(m["d"], before)) and all(d.kind == "light" for d in found):
                out.append((found, "change", [("device", d, "change", step) for d in found]))
        out += [(None, a[0], [a]) for a in self.other(text, short)]
        return out

    def label(self, m):
        """The words that name a timer, "" for none, None if they can't be a name."""
        words = (m["label"] or "").split()
        return None if any(w in NOT_LABELS or w in self.names.words for w in words) else " ".join(words)

    def other(self, text, short):
        out = []
        for pattern in NEW_TIMER:
            if (m := pattern.fullmatch(text)) and (short or re.match("(set|start|make|create|add|give) ", text)):
                length, label = seconds(m["time"]), self.label(m) if "label" in pattern.groupindex else ""
                if length and label is not None:
                    out.append(("timer", length, label))
        for pattern in CANCEL:
            if m := pattern.fullmatch(text):
                if "all" in pattern.groupindex:
                    out.append(("cancel", "all", None, ""))
                elif (label := self.label(m)) is not None:
                    out.append(("cancel", "one", seconds(m["time"]) if m["time"] else None, label))
        if (m := LEFT.fullmatch(text)) and ("left" in text or "timer" in text) and (label := self.label(m)) is not None:
            out.append(("left", "one", seconds(m["time"]) if m["time"] else None, label))
        if TIME.fullmatch(text):
            out.append(("time",))
        if DATE.fullmatch(text):
            out.append(("date",))
        return out

    def sentence(self, text) -> list | None:
        pieces = re.split(r" ([&|]) ", text)
        clauses, marks = pieces[::2], pieces[1::2]
        if marks.count("&") > 8:
            return None
        readings = []
        for cuts in product(*[(True,) if m == "|" else (True, False) for m in marks]):
            parts = [clauses[0]]
            for cut, piece in zip(cuts, clauses[1:]):
                if cut:
                    parts.append(piece)
                else:
                    parts[-1] += f" & {piece}"
            if len(parts) > MAX_COMMANDS:
                continue
            ways = [([], None)]
            for part in parts:
                ways = [(done + actions, (before or []) + [(found, kind) if found else None])
                        for done, before in ways for found, kind, actions in self.clause(part, before)]
            for actions, _ in ways:
                merged = _merge(actions)
                if merged is None:
                    return None  # contradicts itself
                if merged not in readings:
                    readings.append(merged)
        if len(readings) != 1:
            return None
        return readings[0]


def _merge(actions: list) -> list | None:
    """One order for each device. "Turn it on and set it to 50" is 50; "on" and "off" together is None."""
    orders, others = {}, []
    for action in actions:
        if action[0] != "device":
            others.append(action)
            continue
        _, device, *order = action
        old = orders.get(device)
        if old and old != order and not (old[0] == "on" and order[0] in ("level", "speed")):
            return None
        orders[device] = order
    return [("device", d, *orders[d]) for d in sorted(orders, key=lambda d: d.id)] + others


def parse(text: str, names: Names, last=None, short=True) -> list | None:
    plain, question = tidy(text)
    if not plain or len(plain) > 300:
        return None
    actions = _Reader(names, last, short).sentence(plain)
    if actions and question and any(a[0] in ("device", "timer", "cancel") for a in actions):
        return None  # "Gym lights on?"
    return actions or None


# ---- following on from the last change ----

# "And the bedroom", "the bedroom too". Looked for before tidy() strips those words.
ADDS = re.compile(r"((yeah|yes|ok|okay|oh|jarvis|hey jarvis) )*(and|also|plus) .+|.+ (too|as well|also)( please)?")
SAME = re.compile(r"(?:do )?(?:the )?same (?:thing )?(?:for|in|to|with|on) (?P<d>.+)")
NO = re.compile(r"((no|nope|know|oops|sorry|wait|actually|wrong (one|room|light|lights|fan|device|place))( & | |$))+")
CERTAIN = re.compile(r"\b(no|nope|know|oops|wrong)\b")
MEANT = re.compile(r"(?:i (?:meant|mean|said|wanted)|it should (?:be|have been)|make (?:it|that)) (?:to say )?")
UNDO = re.compile(r"(?:undo|reverse|revert)(?: (?:it|that|this|them|(?:the |my )?last (?:one|command|change|thing)))?|"
                  r"(?:put|change|set) (?:it|that|them) (?:back|(?:back )?(?:to )?(?:how|the way) (?:it|they) (?:was|were)(?: before)?)")


@dataclass
class Change:
    """The last thing that was done to devices."""
    orders: list  # (device, order, value)
    before: dict  # by device id: how it was, for those that did change

    @property
    def devices(self):
        return [o[0] for o in self.orders]

    @property
    def order(self):
        """What was done, if it was the same for every device."""
        different = {o[1:] for o in self.orders}
        return different.pop() if len(different) == 1 else None

    @property
    def kind(self):
        kinds = {d.kind for d in self.devices}
        return kinds.pop() if len(kinds) == 1 else ""


def _carry(device: Device, order: str, value) -> tuple | None:
    """The same order for another device: 50 percent for a light is 50 percent speed for a fan."""
    if order in ("on", "off"):
        return order, None
    if order == "change":
        return (order, value) if device.kind == "light" else None
    if order == "other" or order == "speed" and device.kind != "fan" and "%" not in value:
        return None  # a colour, or "speed 2" for a light
    text = str(value).replace("%", " percent") if order == "speed" else f"{value} percent"
    return _level(device, text)


def back(device: Device, was: dict) -> tuple | None:
    """The order that puts a device back how it was."""
    if device.id.startswith("hue "):
        if not was:
            return None
        return ("restore", was) if any(s["on"] for s in was.values()) else ("off", None)
    if was.get("on") is None:
        return None
    if not was["on"]:
        return "off", None
    if device.kind == "fan" and was.get("speed"):
        return "speed", str(was["speed"])
    if device.kind == "light" and was.get("level"):
        return "level", was["level"]
    return "on", None


def follow(text: str, names: Names, last: Change, group: list) -> list | None:
    """What a follow-up to the last change asks for, or None if it isn't clearly one.

    Gives ("device", ...) for what to do, ("undo", ...) for what to put back, and ("them", devices) for what "them"
    means from now on.
    """
    if text.rstrip().endswith("?"):
        return None
    plain, _ = tidy(text)
    spoken = re.sub(r"[^\w\s]", "", text.lower()).strip()

    def again(found):
        """The last order, for these devices."""
        if not found or not last.order or set(found) & set(group):
            return None
        orders = [_carry(d, *last.order) for d in found]
        return None if None in orders else [("device", d, *o) for d, o in zip(found, orders)]

    def undo(devices):
        put = [(d, back(d, last.before[d.id])) for d in devices if d.id in last.before]
        return None if any(o is None for _, o in put) else [("undo", d, *o) for d, o in put]

    def instead(actions, wrong):
        """Put the wrong ones back and do this."""
        put = undo(wrong)
        if not actions or put is None:
            return None
        new = [a[1] for a in actions]
        return actions + put + [("them", tuple([d for d in group if d not in wrong] + new))]

    if m := SAME.fullmatch(plain):
        actions = again(names.find(m["d"], like=last.kind))
        return actions and actions + [("them", (*group, *(a[1] for a in actions)))]
    if ADDS.fullmatch(spoken):
        actions = again(names.find(re.sub(r"^(plus|do|for|in) ", "", plain), like=last.kind))
        return actions and actions + [("them", (*group, *(a[1] for a in actions)))]

    # Corrections
    m = NO.match(plain)
    rest = plain[m.end():] if m else plain
    certain = bool(m and CERTAIN.search(m[0]))
    if UNDO.fullmatch(rest):
        put = undo(last.devices)
        return put and put + [("them", tuple(last.devices))]
    if meant := MEANT.match(rest):
        certain, rest = certain or meant[0].startswith("i "), rest[meant.end():]
    if rest.endswith(" instead"):
        certain, rest = True, rest.removesuffix(" instead")
    rest = rest.strip(" &|")
    if swap := re.fullmatch(r"not (?P<x>.+?)(?: [&|] (?P<d>.+))?", rest) or re.fullmatch(r"(?P<d>.+?)(?: &)? not (?P<x>.+)", rest):
        wrong = names.find(swap["x"], like=last.kind)
        if not wrong or not set(wrong) <= set(last.devices):
            return None
        if not swap["d"]:  # "no, not the gym"
            put = undo(wrong)
            return put and put + [("them", tuple(d for d in group if d not in wrong))]
        return instead(again(names.find(MEANT.sub("", swap["d"]), like=last.kind)), wrong)
    if not certain or not rest:
        return None
    if last.order and last.order[0] in ("level", "speed") and (m := re.fullmatch(rf"(?:to |at |on )?{LEVEL}", rest)):
        levels = [_level(d, m["level"]) for d in last.devices]  # "no, 30 percent"
        return None if None in levels else [("device", d, *v) for d, v in zip(last.devices, levels)] + [("them", tuple(group))]
    if found := names.find(re.sub(r"^(in|for) ", "", rest), like=last.kind):
        return instead(again(found), last.devices)
    # "No, turn on the bedroom lights", after the same was done to the gym
    actions = _Reader(names, last.devices, False).sentence(rest)
    if not actions or any(a[0] != "device" for a in actions):
        return None
    devices = [a[1] for a in actions]
    if set(devices) == set(last.devices):
        return actions
    if last.order and not set(devices) & set(group) and {a[2] for a in actions} == {last.order[0]}:
        return instead(actions, last.devices)
    return None


# ---- doing ----

def _listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _inside(name: str) -> str:
    """For the middle of a sentence: "gym lights", but "TV lights"."""
    return name if name[1:2].isupper() else name[:1].lower() + name[1:]


class Quick:
    def __init__(self, data, heard_names=lambda names: None):
        self.heard_names = heard_names  # told the device names whenever they are looked up
        self.names, self.last, self.last_at, self.change = Names(), None, 0, None
        self.kasa, self.file, self.rang_at = {}, data / "quick.jsonl", 0
        self._again = threading.Event()
        self.place = ""  # the Echo that the last request came from

    # What there is to control

    def refresh(self):
        devices = []
        try:
            self.kasa.update({d["id"]: d for d in kasa.devices()})  # one that is quiet now keeps its name
        except Exception as e:
            log.warning("Kasa: %s", e)
        for d in self.kasa.values():
            devices.append(Device(d["id"], "plug" if kasa.is_plug(d) else "light", d["name"], d["name"]))
        try:
            if hue.paired():
                for name, kind in hue.places():
                    devices.append(Device(f"hue {name}", "plug" if kind == "plug" else "light",
                                          f"{name} lights" if kind in ("room", "zone") else name, name, zone=kind == "zone"))
        except Exception as e:
            log.warning("Hue: %s", e)
            devices += [d for d in self.names.devices if d.id.startswith("hue ")]
        try:
            for fan in fans.load():
                control = fans.control(fan, "speed")[1]
                values = control.get("values") or {}
                top = len(values["range"]) if control.get("type") == "Enum" else int(values.get("max", 0))
                devices.append(Device(fan["id"], "fan", fan["name"], fan["name"], top))
                if fans.control(fan, "light")[0]:
                    devices.append(Device(fan["id"] + " light", "fan light", fan["name"] + " light", fan["name"]))
        except Exception as e:
            log.warning("Fans: %s", e)
        self.names = Names(devices)
        self.heard_names(self.names.spoken())

    def keep_fresh(self):
        def work():
            while True:
                try:
                    self.refresh()
                except Exception:
                    log.exception("couldn't list the devices")
                self._again.wait(REFRESH_S)
                self._again.clear()

        threading.Thread(target=work, daemon=True).start()

    # What "them" and "the timer" mean

    def remember(self, devices, change=None):
        self.last, self.last_at, self.change = list(devices) or None, time.monotonic(), change

    def heard_by(self, place):
        """Which Echo a request came from. "Undo that" in one room must not change what was done from another."""
        if place != self.place:
            self.remember([])
        self.place = place

    def begin(self):
        """A request is going to the model: until it is done, nothing earlier is "the last change"."""
        self.remember([])
        journal.begin()

    def announced(self, kind):
        """A timer or reminder was just said aloud, so "turn it off" isn't about a light any more."""
        self.remember([])
        if kind == "timer":
            self.rang_at = time.monotonic()

    def used_by_model(self, calls: list[tuple[str, dict, str]], reply: str):
        """After the model answered: calls are (tool, input, result)."""
        found, orders = [], {}
        for tool, given, result in calls:
            if tool not in ("set_lights", "set_fan") or "Done" not in result:
                continue
            if tool == "set_lights":
                words = str(given.get("where", "")).lower()
                words = "all the lights" if words in ("all", "everything") else words
            else:
                words = re.sub(r"(?<!fan)$", " fan", re.sub(r"\bceiling ", "", str(given.get("which", "")).lower().strip()))
                if given.get("light") is not None or given.get("light_brightness"):
                    words += " light"
            devices = self.names.find(tidy(words)[0], level=True)
            if not devices:
                found = []
                break
            found += devices
            orders.update({d: (d, *self._order(given)) for d in devices})
        if reply.rstrip().endswith("?"):
            found = []
        before = {d.id: was for d in found if (was := journal.saved().get(d.id))}
        self.remember(dict.fromkeys(found), Change(list(orders.values()), before) if found else None)

    @staticmethod
    def _order(given: dict) -> tuple:
        """The model's tool input as an order. Colours, scenes and directions can be undone but not repeated here."""
        if any(given.get(k) for k in ("color", "scene", "direction", "light_brightness")):
            return "other", str(given)
        if given.get("light") is not None:
            return ("on" if given["light"] else "off"), None
        if (level := given.get("brightness")) is not None:
            return ("level", int(level)) if level > 0 else ("off", None)
        if given.get("brightness_change"):
            return "change", int(given["brightness_change"])
        if given.get("speed") and given.get("on") is not False:
            return "speed", str(given["speed"]).strip().lower()
        return ("off" if given.get("on") is False else "on"), None

    # Deciding

    def plan(self, text: str, short: bool) -> list | None:
        """What to do, or None to leave it to the model. Changes nothing."""
        recent = time.monotonic() - self.last_at < REMEMBER_S
        last = self.last if recent else None
        if answered := task_tools.answer(text):  # they were just asked something about their list
            return [("task", answered)]
        if recent and self.change:
            if actions := follow(text, self.names, self.change, last or []):
                return actions
            # "And the gym to 20 percent" needs no verb just after a change.
            short = short or bool(re.match(r"\s*(and|also)\b", text, re.I))
        if task := task_tools.parse(text):
            return [("task", task)]
        return self._checked(parse(text, self.names, last, short))

    def alone(self, text: str) -> list | None:
        """The same for a step of a routine, which can't mean anything that was said before."""
        return self._checked(parse(text, self.names))

    def _checked(self, actions: list | None) -> list | None:
        named = {a[1] for a in actions or [] if a[0] == "device"}
        if len(named) > 1 and any(d.zone for d in named):
            return None  # a zone may share lights with a room, and they would be changed twice
        running = [i for i in timers.load() if i["kind"] == "timer"] if actions else []
        for i, action in enumerate(actions or []):
            if action[0] not in ("cancel", "left"):
                continue
            what, which, length, label = action
            just_rang = time.monotonic() - self.rang_at < RANG_S
            if what == "cancel" and which == "one" and just_rang and not length and not label:
                actions[i] = ("hush",)
                continue
            chosen = [t for t in running if (not length or t["seconds"] == length) and (not label or t["text"].lower() == label)]
            if which == "one" and (length or label) and len(chosen) != 1 or not running and what == "left":
                return None  # perhaps a reminder, or a name that was misheard
            if what == "cancel" and which == "one" and len(chosen) > 1:
                return None  # let the model ask which
            actions[i] = (what, tuple(t["id"] for t in chosen))
        return actions

    # Acting

    def _device(self, action):
        """Returns the tool call it amounts to, its result, and whether it worked."""
        _, device, order, value = action
        if order == "restore":
            lit = [s for s in value.values() if s["on"]]
            given = {"where": device.where, "brightness": round(lit[0].get("bri", 254) / 2.54)}
            result = hue.restore(value)
            return "set_lights", given, result, result.startswith("Done")
        if device.kind in ("fan", "fan light"):
            given = {"which": device.where}
            given |= {"light": order == "on"} if device.kind == "fan light" else \
                {"speed": value} if order == "speed" else {"on": order == "on"}
            result = fans.set_fan(**given)
            return "set_fan", given, result, result.startswith("Done")
        given = {"where": device.where}
        given |= {"brightness": value} if order == "level" else {"brightness_change": value} if order == "change" else \
            {"on": order == "on"}
        if device.id.startswith("hue "):
            result = hue.set_lights(**given)
            return "set_lights", given, result, result.startswith("Done") and "couldn't be reached" not in result
        # Read it first: its address may belong to another device by now.
        now = kasa.read(self.kasa[device.id]["address"])
        if not now or now["id"] != device.id:
            return "set_lights", given, f"Nothing changed. But {device.name} didn't answer.", False
        said = kasa.change(now, given.get("on"), given.get("brightness"), given.get("brightness_change"))
        return "set_lights", given, f"Done: {said}.", True

    def _try(self, action):
        try:
            return self._device(action)
        except Exception as e:
            log.warning("%s: %s", action[1].name, e)
            fan = action[1].kind.startswith("fan")
            return ("set_fan" if fan else "set_lights", {"which" if fan else "where": action[1].where},
                    f"{action[1].name} didn't answer.", False)

    def run(self, actions: list) -> tuple[list, str]:
        """Do it all. Returns the tool calls as (tool, input, result), and what to say."""
        journal.begin()
        them = next((a[1] for a in actions if a[0] == "them"), None)
        actions = [a for a in actions if a[0] != "them"]
        orders = [a for a in actions if a[0] in ("device", "undo")]
        calls, said, worked = [], [], set()
        if orders:
            with ThreadPoolExecutor(8) as pool:
                results = list(pool.map(self._try, orders))
            calls += [r[:3] for r in results]
            said += self._words(orders, results)
            worked = {a[1].id for a, r in zip(orders, results) if r[3]}
            if not all(r[3] for r in results):
                self._again.set()
        for action in actions:
            if action[0] not in ("device", "undo"):
                tool, given, result, words = self._other(action)
                calls.append((tool, given, result))
                said.append(words)
        done = [a[1:] for a in orders if a[0] == "device"]
        if len(orders) < len(actions):
            self.remember([])
        else:
            if them is None and len({a[1:] for a in done}) == 1:
                them = [a[0] for a in done]
            before = {i: was for i, was in journal.saved().items() if i in worked}
            # After an undo there is nothing left to repeat or undo.
            self.last, self.last_at = list(them or []) or None, time.monotonic()
            self.change = Change(done, before) if done else None
        return calls, " ".join(said)

    def _words(self, orders, results) -> list[str]:
        done, everything = {}, set(self.names.everything())
        for (what, device, order, value), result in zip(orders, results):
            if what == "undo" and result[3]:
                if order == "restore":
                    levels = {round(s.get("bri", 0) / 2.54) if s["on"] else 0 for s in value.values()}
                    order, value = ("level", levels.pop()) if len(levels) == 1 else ("how they were", None)
                state = "back " + {"level": f"at {value} percent", "speed": f"at speed {value}"}.get(order, order)
                done.setdefault(state, []).append(device)
            elif result[3]:
                state = {"level": f"at {value} percent", "change": "brighter" if (value or 0) != -STEP else "dimmer",
                         "speed": f"on {value}" if value in SPEEDS else "at full speed" if value == "max" else
                         f"at {value.replace('%', ' percent')}" if "%" in str(value) else f"at speed {value}"}.get(order, order)
                if "already off" in result[2]:
                    state = "already off"
                done.setdefault(state, []).append(device)
        parts = []
        for state, devices in done.items():
            if len(devices) > 2 and set(devices) == everything:
                parts.append(f"all the lights {state}")
            else:
                parts.append(f"{_listed([_inside(d.name) for d in devices])} {state}")
        unsure = [a[1] for a, r in zip(orders, results) if not r[3] and "didn't confirm" in r[2]]
        away = [a[1] for a, r in zip(orders, results) if not r[3] and a[1] not in unsure]
        bad = [f"I can't reach {'all of ' if d.id.startswith('hue ') else ''}the {_inside(d.name)}" for d in away[:1]]
        if len(away) > 1:
            bad = [f"I can't reach the {_listed([_inside(d.name) for d in away])}"]
        if unsure:
            bad.append(f"the {_listed([_inside(d.name) for d in unsure])} didn't confirm the change")
        text = ", ".join(parts)
        if bad:
            text += (", but " if text else "") + " and ".join(bad)
        return [text[:1].upper() + text[1:] + "."]

    def _other(self, action):
        what, now = action[0], time.time()
        if what == "task":
            return task_tools.run(action[1])
        if what == "timer":
            total, label = action[1:]
            given = {"seconds": total, "label": label}
            result = timers.set_timer(**given)
            if not result.startswith("Started"):
                return "set_timer", given, result, "I can't set another timer, because there are too many already."
            title = result.removeprefix("Started: ").rstrip(".")
            return "set_timer", given, result, f"{title[:1].upper()}{title[1:]} started."
        if what == "hush":
            return "list_timers", {}, timers.list_timers(), "Okay."
        if what == "cancel":
            items = {i["id"]: i for i in timers.load() if i["id"] in action[1]}
            results = [timers.cancel_timer(which=str(i)) for i in items]
            gone = [timers.title(items[i]) for i, r in zip(items, results) if r.startswith("Cancelled")]
            words = "There are no timers running." if not gone else \
                f"{_listed(gone)} cancelled." if len(gone) < 3 else f"{len(gone)} timers cancelled."
            return ("cancel_timer", {"which": ", ".join(map(str, items)) or "all timers"},
                    " ".join(results) or "Nothing cancelled: there are no timers.", words[:1].upper() + words[1:])
        if what == "left":
            items = [i for i in timers.load() if i["id"] in action[1]]
            left = [(timers.title(i), timers.length(max(0, i["at"] - now))) for i in items]
            words = "It has just finished." if not left else f"{left[0][1]} left." if len(left) == 1 else \
                _listed([f"{length} left on the {title}" for title, length in left]) + "."
            return "list_timers", {}, timers.list_timers(), words[:1].upper() + words[1:]
        today = datetime.now()
        exact = f"{today:%A, %B} {today.day}, {today.year}, {timers.clock(today)}"
        return "get_time", {}, exact, f"It's {timers.clock(today)}." if what == "time" else f"It's {today:%A, %B} {today.day}."

    # The record

    def missed(self, text: str, calls: list, took: float, private=False):
        """A request that no rule understood, with what the model did, to find out later which rules are worth adding or widening.
        On this PC only. Whoever calls this leaves out what is about email or the calendar.
        private: something like that was read earlier in the conversation, so what the tools were given could come from there."""
        line = {"at": datetime.now().isoformat(timespec="seconds"), "heard": text[:300], "seconds": round(took, 2),
                "did": [{"tool": tool, "given": {} if private else {k: v if isinstance(v, (int, float)) or v is None else str(v)[:200] for k, v in list((given or {}).items())[:12]},
                         "worked": not str(result).startswith(("Nothing", "Not ", "Error"))} for tool, given, result in calls[:10]]}
        file = self.file.with_name("for-rules.jsonl")
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            with file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
            if file.stat().st_size > MISSED_LINES * 400:
                kept = file.read_text(encoding="utf-8").splitlines()[-MISSED_LINES // 2:]
                file.write_text("\n".join(kept) + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("the list for new rules couldn't be written: %s", e)

    def note(self, text: str, by: str, tools: list[str], took: float):
        """One line for each request, on this PC only. What was said is kept only if it is about devices or timers."""
        words = set(tidy(text)[0].split())
        about = words & (self.names.words | {"light", "lights", "lamp", "fan", "fans", "timer", "timers", "dim", "percent", "brighter"})
        line = {"at": datetime.now().isoformat(timespec="seconds"), "by": by, "tools": tools, "seconds": round(took, 2)}
        if about:
            line["heard"] = text[:300]
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with self.file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
            if self.file.stat().st_size > LOG_LINES * 400:
                kept = self.file.read_text(encoding="utf-8").splitlines()[-LOG_LINES // 2:]
                self.file.write_text("\n".join(kept) + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("couldn't write the record: %s", e)


def as_messages(text: str, calls: list, reply: str) -> list[dict]:
    """The exchange as if the model had done it, so it can follow on from it and keeps using its tools."""
    ids = [f"quick{uuid.uuid4().hex[:20]}" for _ in calls]
    return [
        {"role": "user", "content": [{"text": text}]},
        {"role": "assistant", "content": [{"toolUse": {"toolUseId": i, "name": tool, "input": given}}
                                          for i, (tool, given, _) in zip(ids, calls)]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": i, "status": "success", "content": [{"text": result}]}}
                                     for i, (_, _, result) in zip(ids, calls)]},
        {"role": "assistant", "content": [{"text": reply}]},
    ]


def close_off(messages: list[dict]) -> list[dict]:
    """What to add so that a new request can follow an exchange that was cut short."""
    if not messages:
        return []
    last, extra = messages[-1], []
    if last["role"] == "assistant":
        open_calls = [c["toolUse"]["toolUseId"] for c in last["content"] if "toolUse" in c]
        if not open_calls:
            return []
        extra.append({"role": "user", "content": [
            {"toolResult": {"toolUseId": i, "status": "error", "content": [{"text": "Interrupted."}]}} for i in open_calls]})
    return extra + [{"role": "assistant", "content": [{"text": "I was interrupted."}]}]
