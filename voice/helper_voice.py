"""The setup assistant on the Echos: "why did you do that?", "is everything working?", "use the 24-hour clock".

The voice assistant hands such a question to helper.py, which has the log, the settings and the documentation. Its answer is spoken
as it is. Stricter than on the page, because anyone in the room can hear the answer, and anyone can speak:

    a change is read out by code, with the old and the new value, and only a "yes" right after it saves it
    only a voice that has a profile can change something, and a "yes" that is recognised as somebody else's
                 doesn't count. One short word can be too little to tell: then it counts as the person who spoke just before
    settings that protect something, such as how sure it has to be who is speaking, can only be changed on the page
    from the log it never tells what was private, also with full details on, and not what somebody else asked
"""

import asyncio
import contextlib
import json
import logging
import time
from types import SimpleNamespace

import timers
from history import key_of
from routines import NO, OFFER_S, YES, plain_words
from strands import tool

LONGEST_S = 30  # an Echo gives up after echo.REPLY_S, and the voice assistant's own model needs some of that
CHANGES = {"clock", "questions_thinking", "timed_routines_thinking", "research_minutes", "speaking_voice"}  # what a voice can change
PAGE_ONLY = "That one can only be changed on the Settings page of the web page, on the PC. Tell the user that."
NOT_KNOWN = "Nothing prepared: only a voice with a voice profile can change settings by talking. Tell the user that they can say: set up my voice profile. Or use the Settings page."

PROMPT = """

This time you were asked aloud, by voice, and your answer is read aloud: one to three short sentences, no lists, no symbols, no ids. There is no page and no card to look at, so never mention cards or Apply.
After you prepared a change, the user hears exactly what changes and is asked for a yes. That is added after your words, so don't say it yourself: give only a reason, if they need one.
You can't change routines here. If a change to one would help, say which. The user can then ask for it.
The newest request in the log is the one before this question. Of requests that were private or somebody else's you can't see the words. If that is the one they mean, say that it isn't told aloud."""

log = logging.getLogger("voice.helper")


class Hearing:
    """Who is asking, and what they may hear and change."""

    def __init__(self, person=None, page=False, profiles=False):
        self.person, self.page, self.profiles = person, page, profiles

    @property
    def may_change(self) -> bool:
        return self.page or self.profiles and bool(self.person)

    def theirs(self, owner) -> bool:
        return not owner or self.page or key_of(owner) == key_of(self.person or "")

    def entry(self, e: dict) -> dict:
        """One request from the log, without the words if they aren't for this person's ears."""
        if self.profiles and not self.theirs(e.get("person")):  # nor which routine or tools it was
            e, why = {**e, "person": "somebody else", "routine": "", "tools": ["not told"], "voice": "", "steps": []}, "it was somebody else's"
        elif e.get("sensitive", e.get("full")):  # kept because full details are on
            why = "it was private"
        elif self.profiles and not self.page and not e.get("person") and "setup_help" in e["tools"]:  # on the page it can tell more
            why = "it was about other requests"
        else:
            return e
        return {**e, "hidden": f"words not told aloud, because {why}", "private": True, "heard": "", "said": "", "trouble": e.get("trouble") and "Something went wrong.",
                "steps": [{k: v for k, v in s.items() if k in ("kind", "name", "seconds", "together", "failed")} for s in e["steps"] if s["kind"] != "note"]}


def change_in_words(card: dict) -> str:
    """What code says about a change, so that nobody agrees to something else."""
    said = []
    for row, name in zip(card["rows"], card["new"]):
        old, new = (("the 24-hour clock" if v == 24 else "the 12-hour clock") if name == "clock" else row[k] for k, v in (("old", card["old"][name]), ("new", card["new"][name])))
        said.append(f"{row['name']}: from {old} to {new}.")
    return " ".join(["This would change.", *said, card.get("note", "").replace("Apply also downloads", "It also downloads"), "Shall I do it?"]).replace("  ", " ")


class ByVoice:
    def __init__(self, engines, state=None):
        self.engines, self.state = engines, state  # state: the server's, for changing the voice
        self.offers, self.said = {}, ""  # Echo -> (the change, who asked, when)

    def tool(self):
        @tool
        async def setup_help(question: str) -> str:
            """Ask the setup assistant about yourself: why you did or said something or took long, how you work and what you can do, whether everything is
            connected, and to see or change your settings (12 or 24-hour clock, how long you think, how long you look things up, the voice you speak with).
            Use it alone, without other tools. Its answer is spoken to the user by itself. Not for devices, timers or routines: you have tools for those.

            Args:
                question: The whole question or wish, so that someone who didn't hear the conversation understands it. For "why did you do that?", say what was asked and what happened.
            """
            return await self.help(question)
        return setup_help

    async def help(self, question: str) -> str:
        import helper
        asked = self.engines.looking.asked if self.engines.looking else None
        if not asked or asked.agent is None or not self.engines.helper:
            return "This only works when someone asks for it."
        if getattr(asked, "helped", False):  # two answers, of which one would be spoken, and perhaps not the one with the change
            return "Only one question at a time. The first one is being answered."
        asked.helped = True
        who = self.engines.who
        hearing = Hearing(asked.person, asked.page, bool(who and who.known))
        chat = helper.Chat()
        agent = await asyncio.to_thread(self.engines.helper.build, chat, hearing)
        by = f"by {asked.person}" if asked.person else "on the page" if asked.page else "by a voice you don't know" if hearing.profiles else "by someone"
        at = "" if not asked.speak_on else f", away from the Echos, in {asked.speak_on}" if asked.speak_on in timers.AWAY else f", on the Echo {asked.speak_on}"
        work = asyncio.create_task(self.run(agent, f"(Asked aloud {by}{at}.)\n{question[:1000]}"))
        end = time.monotonic() + LONGEST_S
        try:
            while not work.done() and time.monotonic() < end and not asked.stop.is_set():
                await asyncio.wait([work], timeout=0.1)
        finally:
            chat.maker = None  # a tool that is still running can't prepare anything any more
            if not work.done():
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await work
        if asked.stop.is_set():
            return "Stopped."
        if work.cancelled():
            words = "Sorry, that took too long."
        elif wrong := work.exception():
            log.error("the setup assistant failed on an Echo", exc_info=wrong)
            words = "Sorry, something went wrong while I looked at that."
        else:
            words = work.result()
            if cards := [c for c in chat.cards.values() if c["kind"] == "settings"]:
                place = asked.speak_on or ""
                self.offers[place] = (cards[-1], asked.person, time.monotonic())
                if self.engines.routines:
                    self.engines.routines.forget(place)  # so that a yes can only mean one thing
                words = f"{words} {change_in_words(cards[-1])}".strip()
            words = words or "I couldn't find that out."
        self.said = words
        asked.agent.cancel(message=words, after_current_tools=True)
        return "The user hears the answer now."

    @staticmethod
    async def run(agent, text) -> str:
        said = ""
        async for event in agent.stream_async(text):
            if event.get("event", {}).get("contentBlockStart", {}).get("start", {}).get("toolUse"):
                said = ""  # what it wrote before it looked something up isn't the answer
            said += event.get("data", "")
        return " ".join(said.split())

    def take(self) -> str:
        """What is to be spoken now, once."""
        said, self.said = self.said, ""
        return said

    # ---- the answer to "Shall I do it?" ----

    async def answer(self, text: str, place: str, person) -> tuple | None:
        """(what to say, what was changed), or None if this isn't about a change. Anything but yes or no drops the question."""
        card, asker, when = self.offers.pop(place, (None, None, 0))
        if not card or time.monotonic() - when > OFFER_S:
            return None
        if self.engines.routines:
            self.engines.routines.forget(place)  # one that was made at the same time wasn't read out
        plain = plain_words(text)
        if not YES.fullmatch(plain):
            return ("Okay, I didn't change anything.", {}) if NO.fullmatch(plain) else None
        if key_of(person or "") != key_of(asker or ""):
            return f"I'm not sure that was {asker}, so I didn't change anything.", {}
        wrong = await self.engines.helper.save_settings(card, SimpleNamespace(app=SimpleNamespace(state=self.state)))
        if wrong:
            if not isinstance(wrong, str):
                wrong = json.loads(wrong.body).get("error", "something went wrong.")
            return f"That didn't work: {wrong}", {}
        return "Done.", card["new"]

    def asked(self, place: str):
        """The question has been spoken now, so the time to answer it starts."""
        if offer := self.offers.get(place):
            self.offers[place] = (*offer[:2], time.monotonic())

    def forget(self, place: str):
        self.offers.pop(place, None)
