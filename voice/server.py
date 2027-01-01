"""Hands-free voice page for the home agent. Reachable from this PC only.

    python server.py          start the server
    python server.py --open   start it and open the page

Browser microphone -> speech detection -> Parakeet -> Strands agent -> Pocket TTS -> browser
"""

import argparse
import asyncio
import json
import logging
import os
import re
import struct
import sys
import threading
import time
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agent"))

import numpy as np
import uvicorn
from strands import tool
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.middleware.trustedhost import TrustedHostMiddleware

import admin
import echo
import google_tools
import home_agent
import helper
import home_settings
import judging
import looks
import mailing
import speech
import places
import task_tools
import tasks
import tasks_page
import phone
import telegram
import timers
import watching
import weather
import whats_new
import who
from activity import Activity, Entry, reads_private
from guard import HIDDEN, LOOK_UP, OUTSIDE, REMOVED, SECRET
from helper_voice import ByVoice
from history import History, key_of
from looking import ROUTINE_WAIT_S, Asked, Looking
from research import asker
from home_agent import build_agent, thinking
from alerts import Alerts
from echo import EchoLink, load_settings
from quick import Change, Quick, as_messages, close_off
from routine_clock import RoutineClock
from routines import Book
from speech import (
    CHECK_MS, MAX_SPEECH_MS, MS, PAUSES, RATE, WINDOW,
    Announcements, SentenceSplitter, SpeechDetector, Transcriber, TurnDetector, Voice, Waiting, pause_after, speakable,
)
from who import MODEL as VOICE_MODEL, Voices

PORT = 8090
GUEST_S = home_settings.VOICES["forget_unknown_seconds"]  # an unknown voice's conversation is forgotten this long after its last reply
ORIGINS = {f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"}
log = logging.getLogger("voice")

VOICE_PROMPT = """
Your replies are spoken aloud, so use plain spoken words with no symbols, lists or formatting.
Only email and web addresses are written as usual, like nina@example.com: they are read out correctly.
You cannot check the weather, the news, the current time or anything else live unless a tool
gives it to you. Answer well-known facts yourself, and use
find_places for opening hours and nearby places, track_package for what the shipping emails say about a package, web_search for news, scores and simple facts that change,
and research for exact things that are inside a web page, such as the current version of something, specifications or instructions.
If no tool can help,
say you can't check that, and never guess or make up an answer.
Don't announce that you're about to check or use a tool: use it, then give the answer.
The weather tool gives a SAY THIS sentence and FACTS. For a general weather question, say the
sentence as it is. For a specific one, like whether to take an umbrella, answer it briefly from the FACTS.
Never say the words SAY THIS or FACTS.
What you receive is transcribed speech and may contain mistakes. If a request for a device
doesn't make sense, ask instead of acting."""
SETUP_TOO = "\nFor questions about yourself, such as why you did something, how you work or whether everything is connected, and to see or change your own settings, use setup_help. Never explain or guess it yourself."
ROUTINES_TOO = "\nFor something that should happen every day, at a set time, or whenever they say a certain phrase, use the routine tools."


ROUTINE_PROMPT = """
This request is one step of a routine that the user set up earlier. Nobody can answer you, so don't ask anything back."""
ASK_S = 90  # a step for the model fails after this long, even if the model has stopped answering altogether
ROUTINE_S = 180  # a timed routine is cut short after this long, so that it can't keep the assistant busy

speech.CLOCK_24, speech.DAY_FIRST = home_settings.CLOCK_24, bool(home_settings.HOME) and not judging._american()


class Engines:
    """Models shared by the whole server, loaded once."""

    helper = None  # the chat on the page, which stops when the model is needed here
    by_voice = None  # the setup assistant on the Echos
    mailing = None  # writes emails that wait for an approval on the phone
    looking = None  # looks things up on the web, and goes on in the background if that takes long
    looks, heard = None, {}  # looks at email and the calendar at set times, and where something is being said -> what counts as told once it was heard to the end
    activity, entry, heard_as = None, None, {}  # the log, the request that is being answered, and Echo -> how alike the last voice was to each profile

    def __init__(self, session="voice"):
        self.turn = TurnDetector()
        self.transcriber = Transcriber()
        self.voice = Voice(home_settings.SPEAKING_VOICE)
        self.who = Voices(home_agent.DATA / "voices", google_tools.has_account) if VOICE_MODEL.exists() else None
        self.listen_pool = ThreadPoolExecutor(1)  # speech to text: one job at a time
        self.speak_pool = ThreadPoolExecutor(1)  # text to speech: one job at a time
        self.agent_lock = asyncio.Lock()  # the page and the Echo share one agent
        self.session = session
        self.by_voice = ByVoice(self)
        self.looking = Looking(self, asker(home_agent.model_at(), home_agent.MODEL))
        self.mailing = mailing.Mailing(asker(home_agent.model_at(), home_agent.MODEL, prompt=mailing.PROMPT))
        self.looks = looks.Looks(self, lambda text, form: asker(home_agent.model_at(), home_agent.MODEL, home_settings.ASSISTANT["thinking"], judging.PROMPT)(text, form),
                                 looks.checker(home_agent.model_at(), home_agent.MODEL))
        self.watching = watching.Watching(self.looks, asker(home_agent.model_at(), home_agent.MODEL, home_settings.ASSISTANT["thinking"], watching.PROMPT), looks.checker(home_agent.model_at(), home_agent.MODEL))
        task_tools.look, task_tools.answered = self.looks.ask, self.looks.answered
        self.heard = {}
        self.quick = None if os.environ.get("MUSE_QUICK") == "0" else Quick(home_agent.DATA, self.transcriber.favour)
        self.routines = Book(home_agent.DATA, lambda text: self.quick.alone(text) is not None) if self.quick else None
        self.agent = self.build(session)  # for the page, and for everyone while there are no voice profiles
        self.heard_as = {}
        self.activity = Activity(home_agent.DATA, home_settings.ACTIVITY_DAYS)
        self.people, self.guests = {}, {}  # name -> agent, and Echo -> [agent, when it last replied]
        if self.quick:
            self.quick.keep_fresh()
        # First use is slow, so do it now.
        self.transcriber(np.zeros(RATE, np.float32))
        self.turn(np.zeros(RATE, np.float32))
        for _ in self.voice.stream("Ready.", threading.Event()):
            pass

    def build(self, session, about="", tools=(), memory="home", person=None, routine=False, timed=False):
        """routine: for one step of a routine, which can't change routines or voice profiles. timed: nobody is waiting."""
        if self.who and not routine:
            tools = (*tools, self.profile_tool())
        if self.by_voice and not routine:
            tools = (*tools, self.by_voice.tool())
            about += SETUP_TOO
        if self.routines and not routine:
            about += ROUTINES_TOO
            tools = (*tools, *self.routines.tools(person, lambda: self.who.known if self.who else ()))
        if self.mailing and not routine:
            about += mailing.TOO
            tools = (*tools, *self.mailing.tools())
        return build_agent(
            session,
            extra_prompt=VOICE_PROMPT + about,
            callback_handler=None,
            params=thinking(home_settings.THINKING["timed_routines" if timed else "questions"]),
            extra_tools=tools,
            memory=memory,
            change_tasks=not routine,
            looking=self.looking.tools(for_tasks=not routine) if self.looking else (),
        )

    def apply_settings(self):
        """Use what was just changed on the Settings page. The modules keep their own copy of these."""
        global GUEST_S
        voices, speech.CLOCK_24 = home_settings.VOICES, home_settings.CLOCK_24
        speech.DAY_FIRST = bool(home_settings.HOME) and not judging._american()
        weather.HOME = places.HOME = home_settings.HOME
        places.EXACT = home_settings.EXACT
        who.SURE, who.OTHER = voices["match"], voices["mismatch"]
        echo.SAME_PERSON_S, GUEST_S = voices["same_person_seconds"], voices["forget_unknown_seconds"]
        for agent in (self.agent, *self.people.values(), *(guest[0] for guest in self.guests.values())):
            agent.model.update_config(params={**agent.model.get_config()["params"], **thinking(home_settings.THINKING["questions"])})
        self.activity.days = home_settings.ACTIVITY_DAYS
        self.activity.prune()

    def make_room(self):
        """The model is needed for someone who is waiting, or for a routine."""
        for one in (self.helper, self.looking, self.looks):
            if one:
                one.step_aside()

    async def speak_with(self, name):
        """Change the voice, between two sentences. Raises an exception if it can't be loaded, and then the old one stays."""
        await asyncio.get_running_loop().run_in_executor(self.speak_pool, self.voice.use, name)

    def profile_tool(self):
        @tool
        def set_up_voice_profile() -> str:
            """Start learning the voice of the person who is speaking, so that they get their own conversation. Only when they ask for it."""
            if not timers.here or timers.here in timers.AWAY:
                return "This only works when they say it to an Echo. Tell them that."
            self.who.begin(timers.here)
            return "Started. Now say only this: What's your first name?"

        return set_up_voice_profile

    def agent_for(self, person, place, following=False):
        """The agent that holds this person's conversation. person is None for a voice it doesn't know. Call it with agent_lock held."""
        if not self.who or not self.who.known:
            return self.agent
        guest = self.guests.get(place)
        if guest and time.monotonic() - guest[1] > GUEST_S:
            guest[0].messages.clear()
        if person is None:
            if not guest:
                guest = self.guests[place] = [self.build(None, "\nYou don't know who is speaking. This conversation isn't kept, and you can't "
                                                              "save anything about them. They can say: set up my voice profile.", memory=None), 0]
            guest[1] = time.monotonic()
            return guest[0]
        if person not in self.people:
            key = key_of(person)
            history = History(home_agent.DATA / "history" / f"{key}.jsonl")
            agent = self.build(f"{self.session}-{key}", f"\nYou are talking with {person}. You see only the latest messages: for anything "
                               "earlier that they refer to, use search_history before you say you don't know.", (history.tool(),), memory=f"person-{key}", person=person)
            agent.past, agent.person = history, person
            self.people[person] = agent
        agent = self.people[person]
        if following and guest and guest[0].messages:  # it wasn't sure at first, and now it is
            agent.messages.extend(close_off(agent.messages) + guest[0].messages)
            guest[0].messages.clear()
        return agent

    def use_tasks(self, person, page=False, routine=False):
        """Whose task list the next request may use. A person's own only for their voice, and one for the home while nobody has a voice profile."""
        known = {key_of(p) for p in (self.who.known if self.who else ())}
        person = key_of(person or "")
        if page and not person:  # the page doesn't know who is speaking
            chosen = {key_of(google_tools.page_person() or ""), key_of(home_settings.PAGE_PERSON)} & known
            person = next(iter(chosen or known)) if len(chosen or known) == 1 else ""
        if not known or person in known:
            task_tools.use(person if known else tasks.HOME)
        else:
            task_tools.use(None, "I don't know whose task list to use here. Please use the Tasks page, or ask an Echo." if page else
                           "This routine belongs to nobody, and each person has their own task list. You can choose the person on the Routines page." if routine else
                           "Each person has their own task list, and I'm not sure who is speaking. Please try again with a longer sentence.")

    def transcribe(self, audio):
        return asyncio.get_running_loop().run_in_executor(self.listen_pool, self.transcriber, audio)

    async def ask(self, text, stop, wake_word=False, place="", agent=None):
        """answer(), written down in the activity log."""
        agent = agent or self.agent
        person, profiles = getattr(agent, "person", None), bool(self.who and self.who.known)
        entry = self.entry = Entry(text, place, person, self.heard_as.get(place, "") if profiles else "", reads_private(getattr(agent, "messages", [])),
                                   unknown=profiles and bool(place) and not person, full=home_settings.FULL_DETAILS)
        if self.looking:
            self.looking.asked = Asked(stop, agent, person, place or None, page=not place, unknown=entry.unknown)
        try:
            async for event in self.answer(text, stop, wake_word, place, agent):
                entry.saw(event)
                yield event
        except Exception as e:
            entry.trouble += f"It stopped with an error: {type(e).__name__}. "
            raise
        finally:
            self.heard[place] = task_tools.take_heard()
            self.finish(entry, stop)

    def told(self, place, heard=True, where=""):
        """What was said there was heard to the end, or not. Only then it isn't new any more."""
        said = self.heard.pop(place, [])
        for who, what in said if heard else ():
            try:
                whats_new.told(who, what, where or place or "page")
            except (tasks.Refused, OSError):
                log.exception("what was told couldn't be written down")

    def finish(self, entry, stop):
        entry.stopped, entry.full = stop.is_set(), entry.full and home_settings.FULL_DETAILS  # it may have been switched off meanwhile
        if self.entry is entry:  # an abandoned request can end after the next one began
            self.entry = None
        if self.activity:
            self.activity.add(entry)

    async def answer(self, text, stop, wake_word=False, place="", agent=None):
        """Answer a request, by rule if it is a simple command and otherwise with the model. Yields the agent's events.

        The caller holds agent_lock. Without the wake word (a follow-up, or the page), "gym lights off" may be the TV.
        place is the name of the Echo it was said to, or empty for the page. agent holds the conversation it belongs to.
        """
        began, quick = time.perf_counter(), self.quick
        timers.here = place
        task_tools.take_heard()  # left over from something that failed
        google_tools.asked_by(getattr(agent, "person", None), page=not place)
        self.use_tasks(getattr(agent, "person", None), page=not place)
        if quick:
            quick.heard_by(place)
        if self.by_voice and not stop.is_set():
            self.by_voice.take()  # left over from a request that was interrupted
            if done := await self.by_voice.answer(text, place, getattr(agent, "person", None)):
                self.entry.by = "rule"
                self.entry.did([("change_settings", done[1], done[0])] if done[1] else [])
                yield {"data": done[0] + " "}
                await self.remember(agent, self.exchange(text, [], done[0]))
                self.keep(agent, text, done[0], set())
                return
        # A routine's own phrase comes first, then the rules, then a phrase that is nearly the same, and the model last.
        turn = self.routines and (self.routines.answer(text, place) or self.routines.match(text))
        plan = quick.plan(text, short=wake_word) if quick and not turn else None
        if plan is None and not turn and self.routines:
            turn = self.routines.near(text, place)
        if turn:
            async for event in self.routine_turn(text, turn, stop, place, agent):
                yield event
            return
        if plan is None:
            calls, reply = {}, ""
            if quick:
                quick.begin()
            self.make_room()
            async for event in agent.stream_async(text, cancel_signal=stop):
                reply += event.get("data", "")
                if reply and event.get("message", {}).get("role") == "assistant":
                    yield {"data": " "}  # speak the last sentence now, and not after the check of what was read
                for part in event.get("message", {}).get("content", []):
                    if use := part.get("toolUse"):
                        calls[use["toolUseId"]] = [use["name"], use["input"], ""]
                    elif (done := part.get("toolResult")) and done["toolUseId"] in calls:
                        calls[done["toolUseId"]][2] = " ".join(c.get("text", "") for c in done["content"])
                yield event
            if self.by_voice and (said := self.by_voice.take()) and not stop.is_set():
                reply = said  # the setup assistant's own words
                yield {"data": said + " "}
            if self.by_voice and stop.is_set():
                self.by_voice.forget(place)  # nobody heard what a yes would be about
            if quick:
                quick.used_by_model(list(calls.values()), reply)
                quick.note(text, "model", [c[0] for c in calls.values()], time.perf_counter() - began)
                if not stop.is_set() and self.may_review(text, {c[0] for c in calls.values()}):
                    quick.missed(text, list(calls.values()), time.perf_counter() - began, self.entry.private_before)
            self.keep(agent, text, reply, {c[0] for c in calls.values()})
            return
        if stop.is_set():
            return
        # From here on it is finished whatever happens, and never handed to the model, which might do it twice.
        self.entry.by = "rule"
        self.entry.next_step()
        calls, reply = await asyncio.to_thread(quick.run, plan)
        self.entry.did(calls)
        messages = as_messages(text, calls, reply)
        for part in messages[1]["content"]:
            yield {"event": {"contentBlockStart": {"start": {"toolUse": part["toolUse"]}}}}
        yield {"data": reply + " "}  # the space lets the sentence be spoken at once
        quick.note(text, "rule", [c[0] for c in calls], time.perf_counter() - began)
        await self.remember(agent, messages)
        self.keep(agent, text, reply, {c[0] for c in calls})

    def may_review(self, text, used) -> bool:
        """Whether a request can go in the list for improving the rules: nothing about email or the calendar, and nobody we don't know.
        Only for someone who works on the rules: "log_for_rules" in settings.json, which is off."""
        entry = self.entry
        return bool(home_settings.LOG_FOR_RULES and entry and not entry.unknown and not used & HIDDEN and (used or not entry.private_before)
                    and not re.search(r"\b(e-?mails?|inbox|calendar|appointments?|packages?)\b", text, re.I))

    async def remember(self, agent, messages):
        """Add an exchange that the model had no part in to its conversation."""
        agent.messages.extend(close_off(agent.messages) + messages)
        try:
            agent.conversation_manager.apply_management(agent)
            if agent._session_manager:
                await agent._session_manager.save_snapshot(agent, is_latest=True)
        except Exception:
            log.exception("the conversation couldn't be saved")

    # ---- routines ----

    async def routine_turn(self, text, turn, stop, place, agent):
        """Someone said a routine's phrase, or answered a question about one. Yields events, like ask()."""
        what, routine = turn
        self.entry.by = "routine"
        if stop.is_set():
            return
        began, reply, calls, used, trouble = time.perf_counter(), "", [], set(), ""
        owner = what == "run" and routine.get("person")
        if owner and place and self.who and (self.who.known or google_tools.has_account(owner)) and key_of(getattr(agent, "person", None) or "") != key_of(owner):
            what, routine = "say", f"That routine is only for {owner}, and I'm not sure that's you."
        if what == "say":
            reply = routine
            yield {"data": reply + " "}
        else:
            self.entry.routine = routine["name"]
            async for event in self.run_routine(routine, stop, calls, used):
                reply += event.get("data", "")
                trouble += event.get("trouble", "")
                yield event
            self.routines.ran(routine, trouble.strip())
            if not reply.strip():
                reply = "Done."
                yield {"data": reply + " "}
        reply = reply.strip()
        self.quick.note(text, "routine", [c[0] for c in calls] + sorted(used), time.perf_counter() - began)
        await self.remember(agent, self.exchange(text, calls + self.private_calls(used), reply))
        self.keep(agent, text, reply, used)

    @staticmethod
    def private_calls(used):
        """Leave a trace in the conversation that the reply is about something private, so that the activity log leaves out what follows."""
        return [(name, {}, REMOVED) for name in sorted(used & HIDDEN)]

    @staticmethod
    def exchange(text, calls, reply):
        return as_messages(text, calls, reply) if calls else [
            {"role": "user", "content": [{"text": text}]}, {"role": "assistant", "content": [{"text": reply}]}]

    async def run_routine(self, routine, stop, calls, used, timed=False):
        """Run the steps in order. One that fails doesn't stop the others. Call it with agent_lock held.

        Yields the words to say. "trouble" in an event says what went wrong, and "quiet" that it isn't worth waking anyone for.
        Adds what was done to calls, and the names of the tools the model used to used."""
        quick, orders, before = self.quick, {}, {}
        quick.remember([])
        entry = self.entry or Entry()
        for step in routine["steps"]:
            (kind, words), = step.items()
            entry.note(f"{kind}: {words.strip()}")
            entry.next_step()
            if kind == "do":  # finished even if someone interrupts, so the home isn't left half done
                try:
                    plan = await asyncio.to_thread(quick.alone, words)
                    done, reply = await asyncio.to_thread(quick.run, plan) if plan else ([], "")
                except Exception:
                    log.exception("a step of a routine failed")
                    plan = None
                if not plan:
                    yield {"data": f"I couldn't do this step: {words.strip().rstrip('.')}. ", "trouble": f"couldn't {words}. ", "quiet": True}
                    continue
                calls += done
                entry.did(done)
                if quick.change:
                    orders |= {order[0]: order for order in quick.change.orders}
                    before = quick.change.before | before
                device = [c for c in done if c[0] in ("set_lights", "set_fan")]
                failed = [c for c in device if not c[2].startswith("Done") or "couldn't be reached" in c[2]]
                if failed:
                    yield {"data": reply + " ", "trouble": reply + " ", "quiet": True}
                elif len(device) < len(done):  # the time, or a timer
                    yield {"data": reply + " "}
            elif stop.is_set():
                continue
            elif kind == "say":
                yield {"data": words.strip() + "\n"}
            elif kind == "brief":
                try:
                    self.use_tasks(routine.get("person"), routine=True)
                    text = await asyncio.to_thread(task_tools.briefing)
                except tasks.Refused as e:
                    text = str(e)
                except Exception:
                    log.exception("a step of a routine failed")
                    text = "I couldn't look at what's new."
                    yield {"trouble": "couldn't tell what's new. "}
                entry.did([("get_update", {}, text)])
                yield {"data": text + "\n"}
            else:
                try:
                    async for event in self.ask_step(routine, words, stop, timed):
                        if use := event.get("event", {}).get("contentBlockStart", {}).get("start", {}).get("toolUse"):
                            used.add(use["name"])
                        yield event
                    yield {"data": "\n"}  # so its last sentence isn't joined to the next step
                except Exception:
                    log.exception("a step of a routine failed")
                    yield {"data": "\nI couldn't reach the language model for one of the steps. ", "trouble": "the language model didn't answer. "}
        # "Undo that" means the whole routine, unless the model may have changed something too.
        if orders and not used:
            same = len({order[1:] for order in orders.values()}) == 1
            quick.remember(orders if same else [], Change(list(orders.values()), before))
        else:
            quick.remember([])

    async def ask_step(self, routine, words, stop, timed=False):
        """A step for the model, in a conversation of its own that isn't saved."""
        person, known = routine.get("person"), self.who.known if self.who else ()
        memory = f"person-{key_of(person)}" if person in known else None if known else "home"
        agent = await asyncio.to_thread(self.build, None, ROUTINE_PROMPT, (), memory, None, True, timed)
        # Only the account of the person it belongs to. Otherwise somebody could add a step that reads out the email of whoever starts it.
        self.use_tasks(person, routine=True)
        if key_of(google_tools.reader() or "") != key_of(person or ""):
            google_tools.asked_by(None, routine=True)
        self.make_room()
        events, end = agent.stream_async(words, cancel_signal=stop), time.monotonic() + ASK_S
        while True:
            try:
                event = await asyncio.wait_for(anext(events), max(0.1, end - time.monotonic()))
            except StopAsyncIteration:
                return
            yield event

    async def run_due(self, routine, by="timed"):
        """The steps of a timed routine, or of one that is tried from the page. Devices are switched without a word.
        Returns what tell_due() has to say."""
        stop, calls, used, said, trouble = threading.Event(), [], set(), "", ""
        limit = asyncio.get_running_loop().call_later(ROUTINE_S, stop.set)
        where = routine.get("speak_on")
        try:
            async with self.agent_lock:
                entry = self.entry = Entry(place=where if isinstance(where, str) and where != "all" else "", person=routine.get("person"), by=by, routine=routine["name"],
                                           full=home_settings.FULL_DETAILS)
                timers.here = where if isinstance(where, str) and where != "all" else ""
                if self.looking:
                    self.looking.asked = Asked(stop, None, routine.get("person"), where, page=by == "tried", wait=ROUTINE_WAIT_S)
                self.use_tasks(routine.get("person"), routine=True)
                google_tools.asked_by(routine.get("person"), routine=True)  # nobody else can make or change one of theirs
                try:
                    async for event in self.run_routine(routine, stop, calls, used, True):
                        entry.saw(event)
                        trouble += event.get("trouble", "")
                        if not event.get("quiet"):
                            said += event.get("data", "")
                finally:
                    self.heard[f"routine {routine['name']}"] = task_tools.take_heard()
                    self.finish(entry, stop)
                self.quick.remember([])  # nobody said it just now, so "undo that" can't mean it
        finally:
            limit.cancel()
        return said.strip(), trouble, calls + self.private_calls(used)

    async def tell_due(self, routine, alerts, said, trouble, calls):
        """Say what a timed routine found, once it is quiet."""
        stopped = await alerts.tell(routine, said) if said else None
        if said and stopped is None:
            trouble += "there was no Echo to say it on. "
        where = [routine.get("speak_on") or ""] if isinstance(routine.get("speak_on") or "", str) else routine["speak_on"]
        there = next((n for n in timers.AWAY if all(w.lower() == n.lower() for w in where)), "")  # only there, so a yes at home isn't about it
        self.told(f"routine {routine['name']}", stopped is False, there)
        self.routines.ran(routine, trouble.strip())
        # So that "tell me more about that" works afterwards.
        person, known = routine.get("person"), self.who.known if self.who else ()
        if said and (person in known or not known):
            async with self.agent_lock:
                agent = await asyncio.to_thread(self.agent_for, person, "")
                await self.remember(agent, self.exchange(f"(My routine {routine['name']} ran at its set time.)", calls, said))

    def will_look(self, name, before):
        """Whether a slow tool will really look something up, so that a waiting line fits. before: the tools used already."""
        if name == LOOK_UP:
            return not before & OUTSIDE
        return google_tools.connected() if name in HIDDEN else not (before & SECRET and before & OUTSIDE)  # as in guard.py

    def replied(self, place):
        """This Echo has finished speaking. An unknown voice's time starts now."""
        if guest := self.guests.get(place):
            guest[1] = time.monotonic()
        if self.routines:
            self.routines.asked(place)
        if self.by_voice:
            self.by_voice.asked(place)

    def keep(self, agent, text, reply, used):
        """Add the exchange to the person's history. What it read out of email and the like isn't kept."""
        if past := getattr(agent, "past", None):
            try:
                past.add(text, "(About email, the calendar or earlier conversations. Not kept.)" if used & HIDDEN else reply)
            except OSError:
                log.exception("the history couldn't be saved")

    async def say(self, text, stop):
        """Yield the spoken audio for one sentence as it is made."""
        loop, chunks = asyncio.get_running_loop(), asyncio.Queue()

        def work():
            try:
                for audio in self.voice.stream(text, stop):
                    loop.call_soon_threadsafe(chunks.put_nowait, audio)
            except Exception:
                log.exception("speech failed")
            finally:
                loop.call_soon_threadsafe(chunks.put_nowait, None)

        loop.run_in_executor(self.speak_pool, work)
        spoken = b""
        while (audio := await chunks.get()) is not None:
            spoken += audio
            yield audio
        if isinstance(text, Waiting) and not stop.is_set() and (silence := pause_after(spoken, self.voice.rate)):
            yield silence


async def one(audio):
    yield audio


class Conversation:
    """One browser connection."""

    def __init__(self, ws: WebSocket, engines: Engines):
        self.ws, self.engines = ws, engines
        self.detector = SpeechDetector()
        self.send_lock = asyncio.Lock()
        self.pause, self.push_to_talk, self.talking = "normal", False, False
        # Counts on from the clock, so that a number is never used twice, also after a page connects again
        self.turn_id, self.stop, self.reply = int(time.time()), threading.Event(), None
        self.playing = False  # the browser still has audio to play
        self.requests = 0  # how many times someone has started talking to it
        self.partial = None
        self.helping, self.lines, self.splitter = False, None, None  # talking with the chat in the corner instead (helper.py)
        self.leftover = np.zeros(0, np.float32)
        self.before = deque(maxlen=20)  # audio just before speech was detected
        self.reset_listening()

    def reset_listening(self):
        self.speech, self.in_speech = [], False
        self.silence, self.finished = 0, None
        self.recent = deque(maxlen=10)

    @property
    def busy(self):
        return self.playing or (self.reply is not None and not self.reply.done())

    async def send(self, **message):
        async with self.send_lock:
            await self.ws.send_text(json.dumps(message))

    async def send_audio(self, turn, audio):
        async with self.send_lock:
            await self.ws.send_bytes(struct.pack("<I", turn) + audio)

    # ---- listening ----

    async def on_audio(self, data):
        samples = np.frombuffer(data, "<i2").astype(np.float32) / 32768
        self.leftover = np.concatenate([self.leftover, samples])
        while len(self.leftover) >= WINDOW:
            window, self.leftover = self.leftover[:WINDOW], self.leftover[WINDOW:]
            await self.on_window(window)

    async def on_window(self, window):
        chance = self.detector(window)
        if self.push_to_talk:
            if self.talking:
                self.speech.append(window)
                self.show_partial()
                if len(self.speech) * MS >= MAX_SPEECH_MS:
                    self.talking = False
                    await self.finish_speech()
            return

        if not self.in_speech:
            self.before.append(window)
            # While it is replying, ask for longer and clearer speech, so that a cough
            # or an echo of its own voice doesn't interrupt it.
            limit, needed = (0.7, 8) if self.busy else (0.5, 3)
            self.recent.append(chance > limit)
            if sum(list(self.recent)[-(needed + 2):]) >= needed:
                if self.busy:
                    await self.interrupt(spoken=True)
                self.in_speech, self.speech, self.silence = True, list(self.before), 0
                await self.send(type="state", state="hearing")
            return

        self.speech.append(window)
        if chance > 0.35:
            self.silence, self.finished = 0, None
        else:
            self.silence += MS
        if self.finished is None and self.silence >= CHECK_MS:
            self.finished = self.engines.turn(np.concatenate(self.speech)) > 0.5
        done, unfinished = PAUSES[self.pause]
        if self.silence >= (done if self.finished else unfinished) or len(self.speech) * MS >= MAX_SPEECH_MS:
            await self.finish_speech()
        elif self.silence == 0:
            self.show_partial()

    def show_partial(self):
        """Show the words so far, about every 0.6 seconds."""
        if len(self.speech) % 20 or len(self.speech) * MS > 15_000:
            return
        if self.partial and not self.partial.done():
            return
        speech = self.speech

        async def run():
            text = await self.engines.transcribe(np.concatenate(speech))
            if text and speech is self.speech:  # still the same sentence
                await self.send(type="partial", text=text)

        self.partial = asyncio.create_task(run())

    async def finish_speech(self):
        # Count the reply time from when the talking stopped, including the pause after it.
        speech, ended = self.speech, time.perf_counter() - self.silence / 1000
        self.reset_listening()
        self.before.clear()
        text = await self.engines.transcribe(np.concatenate(speech)) if len(speech) >= 5 else ""
        if any(c.isalnum() for c in text):
            await (self.start_reading if self.helping else self.start_reply)(text, ended)
        else:
            await self.send(type="partial", text="")
            await self.send(type="state", state="listening")

    # ---- replying ----

    @property
    def occupied(self):
        return self.busy or self.in_speech

    async def announce(self, text, sound):
        """Say a timer or reminder. True if someone stopped it, False if it played out, None if it wasn't said."""
        if self.occupied:
            return None
        self.turn_id, self.stop, sentences = self.turn_id + 1, threading.Event(), asyncio.Queue()
        turn, stop = self.turn_id, self.stop
        for sentence in (sound, *speech.in_sentences(text), None):
            sentences.put_nowait(sentence)
        try:
            await self.send(type="reply", turn=turn, text=text)
            self.reply = asyncio.create_task(self.speak(sentences, turn, stop, None))
            await self.reply
            if not stop.is_set():
                await self.send(type="reply_end", turn=turn)
        except (WebSocketDisconnect, RuntimeError):
            return None
        while self.playing and not stop.is_set() and self.still_open():
            await asyncio.sleep(0.1)
        return stop.is_set()

    def still_open(self):
        return app.state.current is self  # the page is still open

    async def interrupt(self, spoken=False):
        self.stop.set()
        self.playing = False
        if self.lines:
            self.lines.put_nowait(None)
        await self.send(type="interrupt", turn=self.turn_id, spoken=spoken)

    async def start_reading(self, text, ended=None):
        """Something for the chat in the corner. The page asks it, and sends back what to read aloud with "say"."""
        if self.busy:
            await self.interrupt()
        self.requests += 1
        previous, self.turn_id, self.stop, self.lines, self.splitter = self.reply, self.turn_id + 1, threading.Event(), asyncio.Queue(), SentenceSplitter()
        await self.send(type="heard", text=text, turn=self.turn_id)
        await self.send(type="state", state="thinking")

        async def read(turn, stop, lines):
            if previous:
                await asyncio.wait([previous])
            await self.speak(lines, turn, stop, ended or time.perf_counter())
            if not stop.is_set():
                await self.send(type="reply_end", turn=turn)

        self.reply = asyncio.create_task(read(self.turn_id, self.stop, self.lines))

    async def start_reply(self, text, ended=None):
        if self.busy:
            await self.interrupt()
        self.requests += 1
        previous, self.turn_id, self.stop = self.reply, self.turn_id + 1, threading.Event()
        await self.send(type="you", text=text)
        await self.send(type="state", state="thinking")
        self.reply = asyncio.create_task(
            self.run_reply(previous, self.turn_id, self.stop, text, ended or time.perf_counter())
        )

    async def run_reply(self, previous, turn, stop, text, ended):
        if previous:
            await asyncio.wait([previous])  # the agent handles one request at a time
        sentences, splitter, announcements = asyncio.Queue(), SentenceSplitter(), Announcements(self.engines.will_look)

        def say(found):
            for sentence in found:
                for kept in announcements.add(sentence):
                    sentences.put_nowait(kept)

        speaker = asyncio.create_task(self.speak(sentences, turn, stop, ended))
        try:
            async with self.engines.agent_lock:
                async for event in self.engines.ask(text, stop):
                    if stop.is_set():
                        continue  # let the agent wind down cleanly
                    if "data" in event:
                        await self.send(type="reply", turn=turn, text=event["data"])
                        say(splitter.add(event["data"]))
                    start = event.get("event", {}).get("contentBlockStart", {}).get("start", {})
                    if tool := start.get("toolUse"):
                        say(splitter.flush())
                        for line in announcements.tool_started(tool["name"]):
                            sentences.put_nowait(line)
                        await self.send(type="tool", turn=turn, name=tool["name"])
            say(splitter.flush())
            for sentence in announcements.flush():
                sentences.put_nowait(sentence)
        except WebSocketDisconnect:
            stop.set()
        except Exception:
            log.exception("reply failed")
            if not stop.is_set():
                await self.send(
                    type="error",
                    text="Muse Glimmer didn't answer. Check that it's running (Start Muse Glimmer.cmd).",
                )
        finally:
            sentences.put_nowait(None)
            await speaker
        self.engines.told("", not stop.is_set())
        if not stop.is_set():
            await self.send(type="reply_end", turn=turn)
        elif self.engines.by_voice:
            self.engines.by_voice.forget("")  # it may not have been heard to the end

    async def speak(self, sentences, turn, stop, ended):
        first = True
        while (sentence := await sentences.get()) is not None:
            ready_made = isinstance(sentence, bytes)  # a sound, not words
            text = sentence if ready_made else speakable(sentence)
            if not text or stop.is_set():
                continue
            text = Waiting(text) if isinstance(sentence, Waiting) else text
            async for audio in one(text) if ready_made else self.engines.say(text, stop):
                if stop.is_set():
                    continue
                if first:
                    first, self.playing = False, True
                    await self.send(type="state", state="speaking")
                    if ended:
                        await self.send(type="timing", ms=round((time.perf_counter() - ended) * 1000))
                try:
                    await self.send_audio(turn, audio)
                except (WebSocketDisconnect, RuntimeError):
                    stop.set()

    # ---- messages from the page ----

    async def on_message(self, message):
        kind = message.get("type")
        if kind == "played" and message.get("turn") == self.turn_id:
            self.playing = False
            if not self.in_speech:
                self.recent.clear()
                await self.send(type="state", state="listening")
        elif kind == "text" and str(message.get("text", "")).strip():
            self.reset_listening()
            await self.start_reply(str(message["text"]).strip()[:4000])
        elif kind == "say" and self.lines and message.get("turn") == self.turn_id and not self.stop.is_set():
            if message.get("again"):  # it starts its answer over
                self.splitter = SentenceSplitter()
                while not self.lines.empty():
                    self.lines.get_nowait()
            for sentence in self.splitter.add(str(message.get("text") or "")[:20_000]):
                self.lines.put_nowait(sentence)
            if message.get("end"):
                for sentence in [*self.splitter.flush(), None]:
                    self.lines.put_nowait(sentence)
        elif kind == "ask" and self.helping and str(message.get("text", "")).strip():
            self.reset_listening()
            await self.start_reading(str(message["text"]).strip()[:4000])
        elif kind == "stop":
            await self.interrupt()
            await self.send(type="state", state="listening")
        elif kind == "mute":
            self.reset_listening()
            self.before.clear()
            self.detector.reset()
        elif kind == "settings":
            if message.get("pause") in PAUSES:
                self.pause = message["pause"]
            self.push_to_talk = bool(message.get("push_to_talk"))
            if bool(message.get("helping")) != self.helping:
                self.helping = not self.helping
                self.before.clear()
                if self.busy:
                    await self.interrupt()
                await self.send(type="state", state="listening")
            self.talking = False
            self.reset_listening()
        elif kind == "talk" and self.push_to_talk:
            if message.get("down") and not self.talking:
                if self.busy:
                    await self.interrupt()
                self.reset_listening()
                self.talking = True
                await self.send(type="state", state="hearing")
            elif not message.get("down") and self.talking:
                self.talking = False
                await self.finish_speech()

    async def close(self):
        self.stop.set()
        if self.lines:
            self.lines.put_nowait(None)
        tasks = [t for t in (self.reply, self.partial) if t]
        if tasks:
            await asyncio.wait(tasks, timeout=10)


@asynccontextmanager
async def lifespan(app):
    print("Loading the speech models...", flush=True)
    app.state.engines = await asyncio.to_thread(Engines)
    app.state.current = None
    links = [EchoLink(app.state.engines, **settings) for settings in load_settings()]
    for link in links:
        link.others = [other for other in links if other is not link]
        print(f"Connecting to {link.name} at {link.host}...", flush=True)
    echos = [asyncio.create_task(link.run()) for link in links]
    teller = Alerts(app.state.engines.voice.rate, links, lambda: app.state.current, app.state.engines.quick)
    app.state.links, app.state.started, app.state.trying, app.state.voice_lock = links, time.time(), set(), asyncio.Lock()
    app.state.engines.helper = helper.Helper(app.state.engines, links)
    app.state.telegram, app.state.phone = telegram.Telegram(app.state.engines), phone.Phone(app.state.engines)
    app.state.telegram.phone, teller.away = app.state.phone, {"telegram": app.state.telegram, "phone": app.state.phone}
    app.state.engines.looking.alerts, app.state.engines.by_voice.state = teller, app.state
    background = [asyncio.create_task(teller.run()), asyncio.create_task(admin.tidy_up(app.state.engines)), asyncio.create_task(app.state.engines.looks.run()), asyncio.create_task(app.state.engines.watching.run()), asyncio.create_task(app.state.telegram.run()), asyncio.create_task(app.state.phone.run())]
    if app.state.engines.routines:
        background.append(asyncio.create_task(RoutineClock(app.state.engines, teller).run()))
    print(f"Ready: http://localhost:{PORT}  (close this window to stop)", flush=True)
    if app.state.open_page:
        webbrowser.open(f"http://127.0.0.1:{PORT}")  # quicker than localhost on Windows
    yield
    await app.state.engines.looking.close()
    running = [*background, *echos]
    for task in running:
        task.cancel()
    await asyncio.gather(*running, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.state.open_page = False
app.include_router(helper.router)
app.include_router(tasks_page.router)
app.include_router(telegram.router)
app.include_router(phone.router)
app.include_router(admin.router)
app.middleware("http")(admin.only_our_page(lambda: ORIGINS))
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.websocket("/ws")
async def talk(ws: WebSocket):
    # Any website could try to connect to a server on this PC, so accept only our own page.
    if ws.headers.get("origin") not in ORIGINS:
        await ws.close(code=1008)
        return
    await ws.accept()
    previous = app.state.current
    if previous:  # one page at a time: the newest wins
        try:
            await previous.send(type="replaced")
            await previous.ws.close()
        except (RuntimeError, WebSocketDisconnect):
            pass
        await previous.close()
    conversation = app.state.current = Conversation(ws, app.state.engines)
    await conversation.send(type="hello", rate=app.state.engines.voice.rate)
    await conversation.send(type="state", state="listening")
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes"):
                await conversation.on_audio(message["bytes"])
            elif message.get("text"):
                await conversation.on_message(json.loads(message["text"]))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        await conversation.close()
        if app.state.current is conversation:
            app.state.current = None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true", help="open the page when ready")
    app.state.open_page = parser.parse_args().open
    logging.basicConfig(level=logging.WARNING)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
