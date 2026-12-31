"""Says timers and reminders aloud when they are due, on the Echos or else on the open voice page.

A timer is said by the Echo it was set on, or another one if that is away. A reminder is said by all of them.

A timer is said three times and a reminder twice, unless you say the wake word or press the Echo's button first.
"""

import asyncio
import logging
import time

import numpy as np

import timers

ROUNDS = {"timer": 3, "reminder": 2}
MAX_TRIES = 3  # when the Echo never confirms it was played: it may well have been heard, so don't go on for ever
TELL_S = 300  # how long a timed routine waits for a chance to speak
QUIET_S = 1.5  # wait for a moment's quiet, so it never talks over a conversation
GAP_S = 3  # between two times, with that moment in it

log = logging.getLogger("voice.alerts")


def chime(rate):
    """Two soft bell notes."""
    out = np.zeros(int(rate * 1.1), np.float32)
    for start, pitch in ((0, 784), (0.22, 1047)):
        t = np.arange(len(out) - int(start * rate)) / rate
        out[int(start * rate):] += 0.22 * np.sin(2 * np.pi * pitch * t) * np.exp(-5 * t) * np.minimum(1, t / 0.005)
    return (out * 32767).astype("<i2").tobytes()


def is_away(name):
    """Whether it is a place outside the home, such as the phone app."""
    return name.lower() in {n.lower() for n in timers.AWAY}


async def nobody():
    return None


class Alerts:
    def __init__(self, rate, echos=(), page=lambda: None, quick=None):
        self.sound, self.echos, self.page, self.quick = chime(rate), echos, page, quick
        self.away = {}  # "telegram" and "phone" -> how to send something there (away.py). Set by the server
        self.tries = {}  # timer or reminder id: how often it was sent without being confirmed

    async def run(self):
        while True:
            try:
                await self.check()
            except Exception:
                log.exception("timers failed")
                await asyncio.sleep(5)
            await asyncio.sleep(0.5)

    async def check(self):
        now, items = time.time(), timers.due()
        if old := {i["id"] for i in items if now - i["at"] > timers.FORGET_S}:
            timers.finished(old)
        items = [i for i in items if i["id"] not in old]
        if self.away:  # what was set there goes there first, in its own time (away.py), and a reminder is said at home too
            if there := {i["id"] for i in items if i.get("sent") == "there" and (i["kind"] == "timer" or not self.targets(i))}:
                self.finished(there)
            items = [i for i in items if i["id"] not in there and (not i.get("chat") or i.get("sent"))]
        if not items:
            return
        first = items[0]
        where = self.targets(first)
        items = [i for i in items if self.targets(i) == where]  # the rest get their turn after this
        if not await self.quiet(first):
            return
        kind = "timer" if any(i["kind"] == "timer" for i in items) else "reminder"
        heard = await self.say(first, " ".join(timers.announcement(i) for i in items), kind)
        if heard is None:
            # Not confirmed, for example because the Echo dropped off the Wi-Fi: try again shortly, but not for ever.
            self.tries = {i["id"]: self.tries.get(i["id"], 0) + 1 for i in items}
            if given_up := {i for i, tries in self.tries.items() if tries >= MAX_TRIES}:
                log.warning("gave up on %d timers or reminders: the Echo never confirmed playing them", len(given_up))
                self.finished(given_up)
            return
        already = max(self.tries.get(i["id"], 0) for i in items)
        self.finished({i["id"] for i in items})
        text = " ".join(timers.announcement(i, i["at"]) for i in items)
        for _ in range(ROUNDS[kind] - 1 - already):
            if heard:
                return
            before = self.requests(first)
            await asyncio.sleep(GAP_S - QUIET_S)
            if self.requests(first) != before or not await self.quiet(first):
                return
            heard = await self.say(first, text, kind)
            if heard is None:
                return

    async def tell(self, routine, text):
        """Say what a timed routine has to say, or what was looked up, once it is quiet. None if there was no chance to."""
        where = routine.get("speak_on")
        names = [where] if isinstance(where, str) else list(where or ())
        far, rest = [n for n in names if is_away(n)], [n for n in names if not is_away(n)]
        if not far:
            return await self.tell_here(routine, text)
        heard, *sent = await asyncio.gather(self.tell_here({**routine, "speak_on": rest}, text) if rest else nobody(), *(self.send(n, routine, text) for n in far))
        return False if heard is None and any(sent) else heard

    async def send(self, name, routine, text) -> bool:
        way = self.away.get(name.lower())
        return bool(way) and await way.send_to(routine.get("person"), text, TELL_S)

    async def tell_here(self, routine, text):
        item, end, tries = {"kind": "routine", "speak_on": routine.get("speak_on"), "page": routine.get("page")}, time.monotonic() + TELL_S, 0
        while time.monotonic() < end and tries < MAX_TRIES:
            if self.targets(item) and await self.quiet(item):
                if (heard := await self.say(item, text, "routine")) is not None:
                    return heard
                tries += 1
            await asyncio.sleep(1)
        return None

    def finished(self, ids):
        timers.finished(ids)
        self.tries = {i: tries for i, tries in self.tries.items() if i not in ids}

    def targets(self, item):
        """Where to say it: the Echos that are connected, or else the page if it is open."""
        if item.get("page"):  # it was asked there
            return [p for p in (self.page(),) if p]
        found = [e for e in self.echos if e.writer]
        where = item.get("speak_on")
        if where and where != "all" and self.echos:  # only there, and not in another room if that one is away
            names = {n.lower() for n in ([where] if isinstance(where, str) else where)}
            return [e for e in found if e.name.lower() in names]
        if item["kind"] == "timer":
            found = [e for e in found if e.name == item.get("echo")] or found[:1]
        return found or [p for p in (self.page(),) if p]

    def requests(self, item):
        return [(t, t.requests) for t in self.targets(item)]

    async def quiet(self, item):
        """Wait briefly for a gap in the conversation."""
        end = time.monotonic() + QUIET_S
        while time.monotonic() < end:
            targets = self.targets(item)
            if not targets or any(t.occupied for t in targets):
                return False
            await asyncio.sleep(0.1)
        return True

    async def say(self, item, text, kind):
        """True if someone stopped it, False if it played to the end, None if it wasn't said."""
        targets = self.targets(item)
        saying = set(targets)

        async def on(target):
            stopped = await target.announce(text, self.sound)
            saying.discard(target)
            if stopped:  # stopping it in one room stops it in the others
                for other in saying:
                    other.stop.set()
            return stopped

        results = await asyncio.gather(*(on(t) for t in targets))
        heard = True if True in results else False if False in results else None
        if heard is not None and self.quick:
            self.quick.announced(kind)
        return heard
