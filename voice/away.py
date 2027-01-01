"""What Telegram (telegram.py) and the phone app (phone.py) have in common: talking with the assistant from somewhere else than an Echo or this PC.

    old words  what has waited for more than ten minutes isn't done any more
    a yes      counts only where the question was asked, and only from someone who could have seen it
    stop       only stops one's own answer
    timers     what was set there rings there, or at home if that isn't possible
"""

import asyncio
import contextlib
import logging
import threading
import time

import tasks
import timers
import whats_new
from history import key_of
from quick import close_off
from speech import written

STALE_S = 600
MOST_WAITING = 5
MOST_TEXT = 4000
ANSWER_S, GRACE_S = 90, 15  # the Echos wait meanwhile. The second is for stopping cleanly
RING_S = 60  # after trying for so long, a timer is said at home instead
QUESTION_GAP_S = 3600  # between two questions that it asks by itself
TOO_LONG = "Sorry, that took too long, so I stopped. What was done before that stays done."

log = logging.getLogger("voice.away")


class Away:
    """One way to reach the assistant from elsewhere. Several people can use it, one after another."""

    place = ""  # what the other parts call it, next to the names of the Echos: one of timers.AWAY

    def __init__(self, engines):
        self.engines = engines
        self.words, self.stop = asyncio.Queue(MOST_WAITING), threading.Event()
        self.last = None  # who asked last
        self.running = None  # whose question is being answered
        self.shown = {}  # whose -> when they could see the last answer. What they wrote before that isn't about it

    # ---- for each way to say how it is done ----

    def reaches(self, key: str) -> bool:
        """Whether something can be sent to this person at all."""
        raise NotImplementedError

    async def send_to(self, person: str | None, text: str, for_s=0, item: dict | None = None) -> bool:
        """Send something that nobody asked for just now. item: the timer or reminder that it is about."""
        raise NotImplementedError

    # ---- who ----

    def people(self) -> dict:
        """Whose list -> the name, for everyone who can use it."""
        known = {key_of(p): p for p in (self.engines.who.known if self.engines.who else ())}
        return known or {tasks.HOME: None}

    def key_for(self, person: str | None, linked) -> str | None:
        """Whose it is, by name or key. Without either it is the only one who is linked."""
        people = self.people()
        there = [k for k in linked if k in people]
        key = key_of(person or "") if key_of(person or "") in people else there[0] if not person and len(there) == 1 else None
        return key if key in there else None

    # ---- questions ----

    def forget(self, key: str):
        """The question at the end of the last answer isn't open any more, because they didn't see it or went on. Its buttons still work."""
        if self.last == key:
            for one in (self.engines.by_voice, self.engines.routines):
                if one:
                    one.forget(self.place)
        if whats_new.asked_at(key) == self.place:
            whats_new.close(key)

    def stop_for(self, key: str) -> list:
        """Stop this person's answer, and take what they have waiting out of the queue. Returns that."""
        if self.running == key:
            self.stop.set()
        gone = []
        for other in [self.words.get_nowait() for _ in range(self.words.qsize())]:
            gone.append(other) if other[0] == key else self.words.put_nowait(other)
        self.forget(key)
        return gone

    async def think(self, key: str, text: str, sent=None, came=None, stop=None, saw=None) -> tuple[str, str]:
        """Ask the assistant. Returns how it went ("said", "stale", "late" or "stopped") and the answer.
        sent: when they sent it. came: when it got here. saw: called with the answer so far. After "said", what counts as told is in engines.heard."""
        engines, stop = self.engines, stop or threading.Event()
        said, late, limit = "", [], None
        try:
            async with engines.agent_lock:
                if self.last not in (None, key):  # a yes can't be about what somebody else was asked
                    engines.by_voice and engines.by_voice.forget(self.place)
                    engines.routines and engines.routines.forget(self.place)
                self.last = key
                if came and came < self.shown.get(key, 0):
                    self.forget(key)  # they wrote this before they saw the question
                if stop.is_set():
                    return "stopped", ""
                if sent and time.time() - sent > STALE_S:  # it waited too long
                    return "stale", ""
                agent = await asyncio.to_thread(engines.agent_for, self.people().get(key), self.place)
                timers.chat = key
                limit = asyncio.get_running_loop().call_later(ANSWER_S, lambda: (late.append(True), stop.set()))
                try:
                    async with asyncio.timeout(ANSWER_S + GRACE_S):
                        async with contextlib.aclosing(engines.ask(text, stop, True, self.place, agent)) as events:
                            async for event in events:
                                if more := event.get("data", ""):
                                    said += more
                                    saw and saw(written(said))
                except TimeoutError:  # it didn't stop by itself
                    agent.messages.extend(close_off(agent.messages))
                finally:
                    timers.chat = ""
        finally:
            if limit:
                limit.cancel()
        if late or stop.is_set():
            engines.told(self.place, False)
            self.forget(key)
            return "late" if late else "stopped", written(said)
        return "said", written(said)

    # ---- timers ----

    async def ring(self):
        """Timers and reminders that were set there. Apart from those of the Echos, which never wait for a slow connection.
        Each is marked as sent, or left for the Echos if that isn't possible (see alerts.py)."""
        while True:
            try:
                for item in timers.due():
                    if item.get("chat") and not item.get("sent") and (item.get("via") or timers.AWAY[0]) == self.place:
                        there = item["chat"] in self.people() and self.reaches(item["chat"])
                        there = there and await self.send_to(item["chat"] if item["chat"] != tasks.HOME else None, timers.announcement(item), RING_S, item)
                        await asyncio.to_thread(timers.mark, item, "there" if there else "home")
            except Exception:
                log.exception("a timer couldn't be sent to %s", self.place)
                await asyncio.sleep(5)
            await asyncio.sleep(0.5)

    # ---- what a look at email found ----

    @staticmethod
    def counts(task: dict | None, message: dict) -> bool:
        """Whether it is still worth sending: not finished, and not told since by voice."""
        going = bool(task) and (task["state"] in tasks.ACTIVE or message["reason"] == whats_new.EMAIL and bool(whats_new.from_email(task)))
        return going and not (task["told"] and task["told"]["at"] > message["at"])

    @staticmethod
    def in_short(messages: list) -> str:
        """Without saying what it is about."""
        n = len(messages)
        if all(m["reason"] == whats_new.EMAIL for m in messages):
            return "There is news about one thing." if n == 1 else f"There is news about {n} things."
        return "One thing needs you." if n == 1 else f"{n} things need you."

    @staticmethod
    def mark(key: str, message: dict):
        with whats_new.changing(key) as state:
            for m in state["messages"]:
                if (m["at"], m["task"], m["reason"]) == (message["at"], message["task"], message["reason"]):
                    m["sent"] = True
