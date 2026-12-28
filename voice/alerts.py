"""Says timers and reminders aloud when they are due, on the Echo or else on the open voice page.

A timer is said three times and a reminder twice, unless you say the wake word or press the Echo's button first.
"""

import asyncio
import logging
import time

import numpy as np

import timers

ROUNDS = {"timer": 3, "reminder": 2}
MAX_TRIES = 3  # when the Echo never confirms it was played: it may well have been heard, so don't go on for ever
GAP_S = {"timer": 4, "reminder": 15}
QUIET_S = 1.5  # wait for a moment's quiet, so it never talks over a conversation

log = logging.getLogger("voice.alerts")


def chime(rate):
    """Two soft bell notes."""
    out = np.zeros(int(rate * 1.1), np.float32)
    for start, pitch in ((0, 784), (0.22, 1047)):
        t = np.arange(len(out) - int(start * rate)) / rate
        out[int(start * rate):] += 0.22 * np.sin(2 * np.pi * pitch * t) * np.exp(-5 * t) * np.minimum(1, t / 0.005)
    return (out * 32767).astype("<i2").tobytes()


class Alerts:
    def __init__(self, rate, echo=None, page=lambda: None, quick=None):
        self.sound, self.echo, self.page, self.quick = chime(rate), echo, page, quick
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
        if not items or not await self.quiet():
            return
        kind = "timer" if any(i["kind"] == "timer" for i in items) else "reminder"
        heard = await self.say(" ".join(timers.announcement(i) for i in items), kind)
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
            before = self.requests()
            await asyncio.sleep(GAP_S[kind])
            if self.requests() != before or not await self.quiet():
                return
            heard = await self.say(text, kind)
            if heard is None:
                return

    def finished(self, ids):
        timers.finished(ids)
        self.tries = {i: tries for i, tries in self.tries.items() if i not in ids}

    def target(self):
        return self.echo if self.echo and self.echo.writer else self.page()

    def requests(self):
        target = self.target()
        return target, target and target.requests

    async def quiet(self):
        """Wait briefly for a gap in the conversation."""
        end = time.monotonic() + QUIET_S
        while time.monotonic() < end:
            target = self.target()
            if not target or target.occupied:
                return False
            await asyncio.sleep(0.1)
        return True

    async def say(self, text, kind):
        """True if someone stopped it, False if it played to the end, None if it wasn't said."""
        target = self.target()
        heard = await target.announce(text, self.sound) if target else None
        if heard is not None and self.quick:
            self.quick.announced(kind)
        return heard
