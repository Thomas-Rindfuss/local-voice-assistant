"""Test the Echo connector against a simulated Echo Dot.

    python tests/test_echo.py talking      commands, questions, silence, interruptions
    python tests/test_echo.py trouble      dropouts, two requests at once, model off
    python tests/test_echo.py alerts       timers and reminders said unasked
    python tests/test_echo.py two          two Echos: each its own timers, reminders on both
    python tests/test_echo.py nearest      two Echos hear the same person: only the nearer one answers
    python tests/test_echo.py learn        setting up a voice profile, half at each of two Echos
    python tests/test_echo.py people       each known voice has its own conversation, others are soon forgotten
    python tests/test_echo.py private      email only for the voice it belongs to
    python tests/test_echo.py routines     a phrase starts a routine, and a timed one speaks on its own Echo
    python tests/test_echo.py research     looking something up that takes long, with another question in between
    python tests/test_echo.py followup     listening again after a reply, without the wake word

Needs Muse Glimmer running and the clips in tests/phrases. Doesn't use the web server, and
keeps its own temporary conversation, so your saved conversation and memories are untouched.

The simulated Dot copies the rules in echo-dot-assist's proto_wyoming.c, wyoming.c and main.c.
It can't tell us anything about the real microphones, wake word or Wi-Fi.
"""

import asyncio
import contextlib
import json
import re
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent / "agent")]

import numpy as np
import soundfile as sf
import soxr

import fake_hue
import google_tools
import home_agent
import home_settings
import tasks
import timers
from echo import EchoLink
from server import Engines

CHUNK = 320  # 20 ms at 16 kHz
SILENCE = b"\0" * CHUNK * 2


def frames(audio):
    audio = np.pad(audio, (0, -len(audio) % CHUNK))
    return [(np.clip(f, -1, 1) * 32767).astype("<i2").tobytes() for f in audio.reshape(-1, CHUNK)]


def clip(number):
    audio, rate = sf.read(HERE / "phrases" / f"{number:02d}.wav", dtype="float32")
    return frames(soxr.resample(audio, rate, 16000))


class Dot:
    """IDLE -> LISTENING -> THINKING -> SPEAKING, as in the Echo's own code."""

    def __init__(self):
        self.state, self.ready, self.muted, self.frozen = "IDLE", False, False, False
        self.streaming, self.flush, self.barge = False, False, False
        self.mic, self.writer, self.connections = deque(), None, 0
        self.queue, self.problems = asyncio.Queue(), []
        self.log, self.heard, self.audio = [], [], bytearray()
        self.link, self.stock, self.follow_ups = None, False, 0
        self.recorded = None  # frames already recorded when the wake word is recognised. None: all of them
        self.confirms = True  # says when it has finished playing
        self.older = False  # without reply-coming, and deaf to the wake word while it is thinking

    def connect(self, engines, follow_up=0, name="Echo"):
        self.link = EchoLink(engines, "127.0.0.1", self.port, follow_up=follow_up, name=name)
        return asyncio.create_task(self.link.run())

    async def start(self):
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.tasks = [asyncio.create_task(self.microphone()), asyncio.create_task(self.playback())]
        return self

    def note(self, what):
        self.log.append((time.perf_counter(), what))

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.note(state)

    async def send(self, kind, data=None, payload=b""):
        if not self.writer or self.frozen:
            return
        body = json.dumps(data).encode() if data else b""
        head = f'{{"type":"{kind}","version":"1.5.4"'
        head += f',"data_length":{len(body)}' if body else ""
        head += f',"payload_length":{len(payload)}' if payload else ""
        with contextlib.suppress(OSError):
            self.writer.write(head.encode() + b"}\n" + body + payload)

    async def serve(self, reader, writer):
        self.writer, self.connections, self.frozen = writer, self.connections + 1, False
        self.note("connected")
        try:
            while True:
                head = await reader.readuntil(b"\n")
                h = json.loads(head)
                size, payload_size = h.get("data_length", 0), h.get("payload_length", 0)
                if len(head) + size >= 8192 or payload_size > 1 << 20:
                    self.problems.append("message too large for the Echo")
                    break
                data = json.loads(await reader.readexactly(size)) if size else {}
                payload = await reader.readexactly(payload_size)
                if not self.frozen:
                    await self.handle(h["type"], data, payload)
        except (OSError, EOFError):
            pass
        self.note("disconnected")
        self.writer, self.ready = None, False
        self.finish()
        writer.close()

    async def handle(self, kind, data, payload):
        if kind == "audio-chunk":
            if self.state != "SPEAKING" and not self.flush:
                self.problems.append("audio without audio-start")
            if not self.flush:
                self.queue.put_nowait(("data", payload))
        elif kind == "ping":
            await self.send("pong")
        elif kind == "describe":
            await self.send("info", {"satellite": {"name": "Simulated Dot"}})
        elif kind == "run-satellite":
            self.ready = True
        elif kind in ("voice-stopped", "transcript"):
            if kind == "transcript":
                self.heard.append(data["text"])
                self.streaming = False
            if self.state == "LISTENING":
                self.set_state("THINKING")
        elif kind == "audio-start":
            if data["width"] != 2:
                self.problems.append("wrong sample width")
            self.streaming = False
            self.set_state("SPEAKING")
            self.queue.put_nowait(("start", data["rate"] * 2))
        elif kind == "audio-stop":
            self.queue.put_nowait(("stop", None))
        elif kind == "continue-conversation" and not self.stock:
            self.note("asked to continue")  # core_listen_again: only from rest, and not muted
            if self.state == "IDLE" and not self.streaming and self.ready and not self.muted:
                self.follow_ups += 1
                self.pipeline(follow_up=True)
        elif kind == "reply-coming" and not self.older:  # core_reply_coming: only from rest
            if self.state == "IDLE" and not self.streaming and self.ready:
                self.set_state("THINKING")
        elif kind == "reply-over" and not self.older:
            if self.state == "THINKING" and not self.streaming:
                self.finish()
        elif kind == "error":
            self.note("error " + data["code"])
            if self.state != "SPEAKING":
                self.finish()

    async def playback(self):
        """Plays in real time. A cut reply is dropped up to its audio-stop, and only then
        does listening start again."""
        rate, until = 48000, 0
        while True:
            kind, value = await self.queue.get()
            if kind == "start":
                rate, until = value, time.perf_counter()
            elif kind == "data" and not self.flush:
                self.audio += value
                until = max(until, time.perf_counter()) + len(value) / rate
                while time.perf_counter() < until - 0.1 and not self.flush:
                    await asyncio.sleep(0.01)
            elif kind == "stop":
                while time.perf_counter() < until and not self.flush:
                    await asyncio.sleep(0.01)
                self.flush = False
                if self.confirms:
                    await self.send("played")
                self.finish()

    def finish(self):
        self.streaming = False
        self.set_state("IDLE")
        if self.barge and self.ready:
            self.barge = False
            self.pipeline()

    def pipeline(self, follow_up=False):
        self.set_state("LISTENING")
        extra = {"follow_up": True} if follow_up else {"wake_word_name": "alexa"}
        asyncio.create_task(self.send("run-pipeline", {"start_stage": "asr", "end_stage": "tts", **extra}))
        self.mic.extendleft([SILENCE] * 40)  # the Echo's 0.8 s lead-in
        self.burst = len(self.mic) if self.recorded is None else 40 + self.recorded  # what it already recorded goes out at once
        self.streaming = True

    async def microphone(self):
        self.burst, at = 0, time.perf_counter()
        while True:
            if self.streaming and not self.muted:
                block = self.mic.popleft() if self.mic else SILENCE
                await self.send("audio-chunk", {"rate": 16000, "width": 2, "channels": 1}, block)
            if self.burst:
                self.burst -= 1
                await asyncio.sleep(0)
                at = time.perf_counter()
                continue
            at += CHUNK / 16000
            await asyncio.sleep(max(0, at - time.perf_counter()))

    # ---- what a person does ----

    def wake(self, speech=()):
        """Say the wake word, then these recorded frames."""
        self.mic = deque(speech)
        if self.state == "IDLE" and self.ready:
            self.pipeline()
        elif self.state == "SPEAKING":
            self.note("cut")
            self.flush = self.barge = True
        elif self.state == "THINKING" and self.ready and not self.older:
            self.note("cut")
            self.finish()
            self.pipeline()

    async def until(self, state, seconds=30, after=0):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            if any(s == state for _, s in self.log[after:]):
                return True
            await asyncio.sleep(0.02)
        return False

    async def quiet(self, after, seconds=40):
        """Wait until the request is completely over. A long reply is IDLE between its parts."""
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            over = self.link.reply is None or self.link.reply.done()
            if self.state == "IDLE" and over and any(s == "IDLE" for _, s in self.log[after:]):
                return True
            await asyncio.sleep(0.02)
        return False

    async def ask(self, speech, seconds=40):
        """Speak, wait for the whole reply, and return what was heard and the reply's audio."""
        mark, words = len(self.log), len(self.heard)
        self.audio = bytearray()
        self.wake(speech)
        done = await self.quiet(mark, seconds)
        return done, " ".join(self.heard[words:]), bytes(self.audio)

    def when(self, state, after=0):
        return next((t for t, s in self.log[after:] if s == state), None)


failures = 0


def report(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


class BrokenAgent:
    async def stream_async(self, *args, **kwargs):
        raise ConnectionError("pretend the model is off")
        yield


async def setup(follow_up=0):
    home_agent.DATA = Path(tempfile.mkdtemp(prefix="echo-test-"))
    tasks.FOLDER = home_agent.DATA / "assistant"
    timers.FILE = home_agent.DATA / "timers.json"
    home_settings.FILE = home_agent.DATA / "settings.json"
    home_settings.FILE.write_text("{}")
    google_tools.FOLDER, google_tools.TOKEN_FILE = home_agent.DATA / "google", home_agent.DATA / "google" / "token.bin"
    fake_hue.install()
    tools = []
    engines = await asyncio.to_thread(Engines, "echo-test")
    original = engines.ask

    async def watched(*args, **kwargs):
        async for event in original(*args, **kwargs):
            start = event.get("event", {}).get("contentBlockStart", {}).get("start", {})
            if start.get("toolUse"):
                tools.append(start["toolUse"]["name"])
            yield event

    engines.ask = watched

    async def words(audio):
        samples = np.frombuffer(audio, "<i2").astype(np.float32) / 32768
        return await engines.transcribe(soxr.resample(samples, engines.voice.rate, 16000)) if len(samples) else ""

    dot = await Dot().start()
    link = dot.connect(engines, follow_up)
    await asyncio.sleep(1)
    long = b"".join([a async for a in engines.say(
        "Tell me about the history of the Moon landings in six sentences.", threading.Event())])
    long = soxr.resample(np.frombuffer(long, "<i2").astype(np.float32) / 32768, engines.voice.rate, 16000)
    return engines, dot, link, tools, words, long


async def talking():
    engines, dot, link, tools, words, long = await setup()
    report("connects and gets the Echo ready", dot.ready)

    done, heard, audio = await dot.ask(clip(0))
    report("spoken command uses the tool", done and tools == ["set_lights"], f"{heard!r} -> {await words(audio)!r}")
    done, heard, audio = await dot.ask(clip(3))
    report("spoken question", done and bool(audio), f"{heard!r} -> {await words(audio)!r}")
    done, heard, audio = await dot.ask(clip(4))
    said = await words(audio)
    report("follow-up remembers the topic", done and "million" in said, f"{heard!r} -> {said!r}")

    mark, began = len(dot.log), time.perf_counter()
    dot.wake()
    done = await dot.until("IDLE", 15, mark)
    report("wake word, then nothing said", done and dot.when("error stt-no-text-recognized", mark) is not None
           and dot.when("SPEAKING", mark) is None, f"gave up after {time.perf_counter() - began:.1f}s")

    mark = len(dot.log)
    dot.wake(clip(3)[:20])
    await asyncio.sleep(0.3)
    dot.muted = True
    done = await dot.until("IDLE", 10, mark)
    dot.muted = False
    report("mute in the middle of a request", done)

    stop = b"".join([a async for a in engines.say("Never mind.", threading.Event())])
    stop = soxr.resample(np.frombuffer(stop, "<i2").astype(np.float32) / 32768, engines.voice.rate, 16000)
    mark = len(dot.log)
    done, heard, audio = await dot.ask(frames(stop))
    report("'never mind' ends quietly", done and not audio and dot.when("SPEAKING", mark) is None)

    # A long reply, interrupted by the wake word and a new command.
    mark, tools[:] = len(dot.log), []
    dot.wake(frames(long))
    speaking = await dot.until("SPEAKING", 30, mark)
    await asyncio.sleep(1.5)
    cut = len(dot.log)
    dot.wake(clip(0))
    await dot.until("LISTENING", 30, cut)
    waited = (dot.when("LISTENING", cut) or 0) - (dot.when("cut", cut) or 0)
    await dot.quiet(cut)
    report("interrupting a reply with a new command", speaking and tools == ["set_lights"],
           f"heard {dot.heard[-1]!r}; listening again {waited:.1f}s after the interruption")

    mark = len(dot.log)
    done, heard, audio = await dot.ask(frames(long), 90)
    parts = sum(s == "SPEAKING" for _, s in dot.log[mark:])
    said = await words(audio)
    report("a long reply arrives complete", done and len(said.split()) > 40, f"{len(audio) / 48000:.0f}s in {parts} parts, ends {said[-60:]!r}")
    report("the Echo never got a message it can't handle", not dot.problems, str(dot.problems))
    link.cancel()


async def waiting():
    """The ring while it works on an answer, and the wake word during that time. The answers are made up."""
    engines, dot, link, tools, words, long = await setup()
    plan, asked = {}, []

    async def ask(text, stop, **_):
        asked.append(text)
        first = len(asked) == 1
        slow = plan.get("slow", 0) if first else 0
        if plan.get("tool") and first:
            yield {"event": {"contentBlockStart": {"start": {"toolUse": {"name": "web_search"}}}}}
        for _ in range(int(slow * 20)):
            await asyncio.sleep(0.05)
        if not (plan.get("empty") and first):
            yield {"data": "The parcel comes tomorrow morning." if first else "This is the second answer."}
        if plan.get("late") and first:  # such as the check for hidden orders
            await asyncio.sleep(6)

    engines.ask, hear = ask, engines.transcribe

    async def go(**given):
        plan.clear()
        plan.update(given)
        asked.clear()
        dot.audio = bytearray()
        mark = len(dot.log)
        dot.wake(clip(5))
        return mark

    def dark(mark):
        """How long the ring was dark before the reply was over."""
        log = [(t, s) for t, s in dot.log[mark:] if s in ("IDLE", "LISTENING", "THINKING", "SPEAKING")]
        return sum(b[0] - a[0] for a, b in zip(log, log[1:]) if a[1] == "IDLE")

    mark = await go(tool=True, slow=5)
    done = await dot.quiet(mark)
    await asyncio.sleep(0.3)
    states = [s for _, s in dot.log[mark:]]
    said = await words(bytes(dot.audio))
    report("the ring stays lit between a waiting line and the answer", done and dark(mark) < 0.6 and states[-1] == "IDLE"
           and states.count("THINKING") == 2 and "morning" in said, f"dark for {dark(mark):.1f}s, {states}, {said!r}")

    mark = await go(tool=True, slow=6)
    await dot.until("SPEAKING", 30, mark)
    await dot.until("IDLE", 30, mark)
    await dot.until("THINKING", 5, dot.log.index(next(x for x in dot.log[mark:] if x[1] == "IDLE")))
    await asyncio.sleep(0.5)
    cut, dot.audio = len(dot.log), bytearray()
    dot.wake(clip(0))
    heard_again = await dot.until("LISTENING", 1, cut)
    done = await dot.quiet(cut)
    said = await words(bytes(dot.audio))
    report("the wake word after a waiting line", heard_again and done and len(asked) == 2 and "second" in said and "morning" not in said, repr(said))

    mark = await go(slow=4)
    await dot.until("THINKING", 30, mark)
    await asyncio.sleep(1.5)
    cut = len(dot.log)
    dot.wake(clip(0))
    heard_again = await dot.until("LISTENING", 1, cut)
    done = await dot.quiet(cut)
    said = await words(bytes(dot.audio))
    report("the wake word before the first words", heard_again and done and len(asked) == 2 and "second" in said and "morning" not in said, repr(said))

    async def slowly(audio):
        text = await hear(audio)
        await asyncio.sleep(0.8)
        return text

    engines.transcribe = slowly
    mark = await go()
    await dot.until("THINKING", 30, mark)
    await asyncio.sleep(0.2)
    cut = len(dot.log)
    dot.wake(clip(0))
    done = await dot.quiet(cut)
    engines.transcribe = hear
    report("the wake word while it is still working out what was said", done and len(asked) == 1 and bool(dot.audio)
           and any(s == "SPEAKING" for _, s in dot.log[cut:]), f"{asked} {[s for _, s in dot.log[cut:]]}")

    mark = await go(tool=True, slow=3, empty=True)
    done = await dot.quiet(mark)
    await asyncio.sleep(0.5)
    report("nothing more to say: the ring goes out", done and dot.state == "IDLE" and not dot.streaming, f"{[s for _, s in dot.log[mark:]]}")

    mark = await go(late=True)
    done = await dot.quiet(mark)
    await asyncio.sleep(0.3)
    states = [s for _, s in dot.log[mark:]]
    report("after the answer the ring doesn't light again", done and states.count("THINKING") == 1 and "SPEAKING" in states, f"{states}")

    dot.older = True
    mark = await go(tool=True, slow=3)
    done = await dot.quiet(mark)
    said = await words(bytes(dot.audio))
    report("a Dot without this update works as before", done and "morning" in said, repr(said))
    report("nothing went wrong", not dot.problems, dot.problems)


async def trouble():
    engines, dot, link, tools, words, long = await setup()
    # The connection drops while it's talking.
    mark = len(dot.log)
    dot.wake(frames(long))
    await dot.until("SPEAKING", 30, mark)
    count = dot.connections
    dot.writer.transport.abort()
    end = time.perf_counter() + 20
    while (dot.connections == count or not dot.ready) and time.perf_counter() < end:
        await asyncio.sleep(0.05)
    done, heard, audio = await dot.ask(clip(5))
    report("reconnects after a dropped connection", dot.connections > count and done and bool(audio), f"{heard!r}")

    # The Echo stays "connected" but stops answering.
    count, dot.frozen, began = dot.connections, True, time.perf_counter()
    while dot.connections == count and time.perf_counter() - began < 40:
        await asyncio.sleep(0.05)
    noticed = time.perf_counter() - began
    end = time.perf_counter() + 20
    while not dot.ready and time.perf_counter() < end:
        await asyncio.sleep(0.05)
    done, heard, audio = await dot.ask(clip(5))
    report("recovers when the Echo stops answering", done and bool(audio), f"reconnected after {noticed:.0f}s")

    # Two people asking at the same moment share one agent, as the web page and Echo do.
    other = await Dot().start()
    second = other.connect(engines)
    await asyncio.sleep(1)
    a, b = await asyncio.gather(dot.ask(clip(3)), other.ask(clip(5)))
    report("two requests at once", a[0] and b[0] and bool(a[2]) and bool(b[2]), f"{a[1]!r} and {b[1]!r}")
    second.cancel()

    # The model hangs after a slow tool has started: the waiting line isn't the reply, so it still gives up.
    import echo

    async def hangs(text, stop, **given):
        yield {"event": {"contentBlockStart": {"start": {"toolUse": {"name": "web_search", "toolUseId": "1"}}}}}
        while not stop.is_set():
            await asyncio.sleep(0.05)

    real_ask, limit, engines.ask, echo.REPLY_S = engines.ask, echo.REPLY_S, hangs, 5
    mark, dot.audio, began = len(dot.log), bytearray(), time.perf_counter()
    dot.wake(clip(5))
    while dot.when("error timeout", mark) is None and time.perf_counter() - began < 20:
        await asyncio.sleep(0.05)
    said = await words(bytes(dot.audio))
    await asyncio.sleep(0.5)
    report("gives up on a model that hangs after 'let me look that up'", dot.when("error timeout", mark) is not None
           and "look" in said.lower() and not engines.agent_lock.locked(), f"{said!r} {dot.log[mark:]}")
    engines.ask, echo.REPLY_S = real_ask, limit

    engines.agent = BrokenAgent()
    done, heard, audio = await dot.ask(clip(5))
    said = await words(audio)
    report("says so when the model is off", done and "sorry" in said.lower(), repr(said))

    report("the Echo never got a message it can't handle", not dot.problems + other.problems, str(dot.problems + other.problems))
    link.cancel()
    await asyncio.gather(link, second, return_exceptions=True)


async def followup():
    engines, dot, link, tools, words, long = await setup(follow_up=2)

    async def spoken(text):
        audio = b"".join([a async for a in engines.say(text, threading.Event())])
        return frames(soxr.resample(np.frombuffer(audio, "<i2").astype(np.float32) / 32768, engines.voice.rate, 16000))

    async def first_reply(speech):
        """Wake word and a request. True once it is listening again."""
        dot.wake(speech)
        count, end = dot.follow_ups, time.perf_counter() + 40
        while dot.follow_ups == count and time.perf_counter() < end:
            await asyncio.sleep(0.02)
        return dot.follow_ups > count

    # A question, then a second one without the wake word, then silence.
    again = await first_reply(clip(3))
    dot.audio, words_before, mark = bytearray(), len(dot.heard), len(dot.log)
    dot.mic.extend(clip(4))
    count, end = dot.follow_ups, time.perf_counter() + 40
    while dot.follow_ups == count and time.perf_counter() < end:
        await asyncio.sleep(0.02)
    said, began = await words(bytes(dot.audio)), time.perf_counter()
    report("second question without the wake word", again and "million" in said, f"{dot.heard[words_before:]} -> {said!r}")
    mark = len(dot.log)
    done = await dot.until("IDLE", 10, mark)
    quiet = time.perf_counter() - began
    await asyncio.sleep(1)
    report("then silence: stops quietly", done and dot.state == "IDLE" and dot.follow_ups == count + 1
           and dot.when("SPEAKING", mark) is None and quiet < 5, f"after {quiet:.1f}s")

    again, thanks = await first_reply(clip(0)), await spoken("No, thank you.")
    mark, count = len(dot.log), dot.follow_ups
    dot.mic.extend(thanks)
    done = await dot.until("IDLE", 15, mark)
    await asyncio.sleep(1)
    report("'no, thank you' ends the conversation", again and done and dot.follow_ups == count
           and dot.when("SPEAKING", mark) is None)

    # The wake word during the reply starts a request of its own, not a follow-up.
    mark, count = len(dot.log), dot.follow_ups
    from helper_voice import ByVoice
    engines.by_voice = ByVoice(engines)
    dot.wake(clip(3))
    await dot.until("SPEAKING", 30, mark)
    engines.by_voice.offers[dot.link.name] = ({}, None, time.monotonic())  # as if this reply asked "Shall I do it?"
    await asyncio.sleep(1)
    cut = len(dot.log)
    dot.wake()
    await dot.until("LISTENING", 10, cut)
    await asyncio.sleep(0.5)
    report("interrupting still works", dot.state == "LISTENING" and dot.follow_ups == count)
    report("a change that wasn't heard to the end can't be agreed to", not engines.by_voice.offers, engines.by_voice.offers)
    engines.by_voice = None
    await dot.quiet(cut)

    mark, count = len(dot.log), dot.follow_ups
    dot.wake(clip(0))
    await dot.until("SPEAKING", 30, mark)
    dot.muted = True
    await dot.until("asked to continue", 30, mark)
    await asyncio.sleep(0.5)
    report("muted during the reply: doesn't listen", dot.state == "IDLE" and dot.follow_ups == count)
    dot.muted = False

    dot.stock, count = True, dot.follow_ups
    done, heard, audio = await dot.ask(clip(0))
    await asyncio.sleep(1)
    report("an Echo without the change works as before", done and bool(audio) and dot.state == "IDLE"
           and dot.follow_ups == count and dot.connections == 1)
    dot.stock = False

    dot.link.follow_ups = 10
    count, dot.link.start_listening = dot.follow_ups, _keep_count(dot.link)
    done, heard, audio = await dot.ask(clip(0))
    await asyncio.sleep(0.5)
    report("stops after ten in a row", done and bool(audio) and dot.follow_ups == count)

    report("the Echo never got a message it can't handle", not dot.problems, str(dot.problems))
    link.cancel()


async def alerts():
    from alerts import Alerts

    engines, dot, link, tools, words, long = await setup()
    page = asyncio.create_task(Alerts(engines.voice.rate, [dot.link], quick=engines.quick).run())

    def spoken(after):
        return sum(s == "SPEAKING" for _, s in dot.log[after:])

    async def settled(rounds, after, seconds=60):
        end = time.perf_counter() + seconds
        while (spoken(after) < rounds or dot.state != "IDLE") and time.perf_counter() < end:
            await asyncio.sleep(0.02)
        return spoken(after)

    mark = len(dot.log)
    timers._add({"kind": "reminder", "text": "take out the trash", "at": time.time() + 1, "repeat": ""})
    await settled(2, mark)
    await asyncio.sleep(6)
    said = await words(bytes(dot.audio))
    ends, starts = ([t for t, s in dot.log[mark:] if s == state] for state in ("IDLE", "SPEAKING"))
    pause = starts[1] - ends[0]
    report("with about three seconds in between", 2.5 < pause < 4.5, f"{pause:.1f} s")
    report("a reminder is said twice, then stops", spoken(mark) == 2 and said.lower().count("trash") == 2 and not timers.load(), repr(said))

    mark = len(dot.log)
    timers._add({"kind": "timer", "text": "rice", "seconds": 600, "at": time.time(), "repeat": ""})
    await settled(3, mark)
    await asyncio.sleep(8)
    report("a timer is said three times, then stops", spoken(mark) == 3 and not timers.load(), f"{spoken(mark)} rounds")

    mark, dot.confirms = len(dot.log), False
    timers._add({"kind": "reminder", "text": "call home", "at": time.time(), "repeat": ""})
    await settled(3, mark)
    await asyncio.sleep(14)
    report("stops after three even if the Echo never confirms it", spoken(mark) == 3 and not timers.load(), f"{spoken(mark)} rounds")
    dot.confirms = True

    # A timer repeats until someone says the wake word, even between two rounds.
    mark = len(dot.log)
    timers._add({"kind": "timer", "text": "pasta", "seconds": 600, "at": time.time(), "repeat": ""})
    await settled(2, mark)
    dot.wake()
    await dot.until("error stt-no-text-recognized", 15, mark)
    await asyncio.sleep(6)
    report("the wake word between rounds stops a timer", spoken(mark) == 2 and not timers.load(), f"{spoken(mark)} rounds")

    mark = len(dot.log)
    timers._add({"kind": "timer", "text": "eggs", "seconds": 300, "at": time.time(), "repeat": ""})
    await dot.until("SPEAKING", 20, mark)
    await asyncio.sleep(1)
    dot.wake(clip(0))
    await dot.until("THINKING", 20, mark)
    await settled(2, mark)
    await asyncio.sleep(6)
    report("talking over a timer stops it and is answered", tools[-1:] == ["set_lights"] and spoken(mark) == 2 and not timers.load(),
           f"{tools} {spoken(mark)}")

    # One that comes due in the middle of a request waits for the reply.
    mark, dot.audio = len(dot.log), bytearray()
    dot.wake(clip(3))
    timers._add({"kind": "reminder", "text": "stretch", "at": time.time(), "repeat": ""})
    await dot.until("THINKING", 20, mark)
    await settled(2, mark)
    said = (await words(bytes(dot.audio))).lower()
    report("doesn't talk over a conversation", (told := re.search("mile|kilomet", said)) and told.start() < said.find("stretch"), repr(said))
    await asyncio.sleep(5)

    # Said once the Echo is back.
    server, mark = dot.server, len(dot.log)
    dot.frozen = True
    timers._add({"kind": "timer", "text": "tea", "seconds": 60, "at": time.time(), "repeat": ""})
    dot.writer.transport.abort()
    server.close()
    await asyncio.sleep(4)
    waiting = len(timers.load())
    dot.server = await asyncio.start_server(dot.serve, "127.0.0.1", dot.port)
    await settled(1, mark, 40)
    report("waits for the Echo to come back", waiting == 1 and spoken(mark) >= 1 and not timers.load(), f"{waiting} waiting, {len(timers.load())} left")
    report("the Echo never got a message it can't handle", not dot.problems, str(dot.problems))
    page.cancel()
    link.cancel()


async def two():
    import echo
    from alerts import Alerts

    folder = Path(tempfile.mkdtemp(prefix="echo-two-"))
    echo.SETTINGS = folder / "echo.json"

    def settings(text):
        echo.SETTINGS.write_text(text)
        return [(s["name"], s["host"], s["follow_up"]) for s in echo.load_settings()]

    report("no echo.json: no Echos", echo.load_settings() == [])
    report("one Echo, as before", settings('{"host": "a"}') == [("Echo", "a", 5)])
    report("two Echos", settings('{"follow_up": 3, "echos": [{"name": "Kitchen", "host": "a"}, {"host": "b", "follow_up": 0}]}')
           == [("Kitchen", "a", 3), ("Echo 2", "b", 0)])
    for bad in ('{"echos": [{"host": "a"}, {"host": "a"}]}', '{"echos": [{"name": "X", "host": "a"}, {"name": "X", "host": "b"}]}',
                '{"echos": [{"name": "X"}]}', '{"echos": ["a"]}', "oops"):
        report(f"refused: {bad}", settings(bad) == [])

    engines, a, link, tools, words, long = await setup()
    b = await Dot().start()
    links = [link, b.connect(engines, name="Bedroom")]
    await asyncio.sleep(1)
    page = asyncio.create_task(Alerts(engines.voice.rate, [a.link, b.link], quick=engines.quick).run())

    async def say(text):
        audio = b"".join([x async for x in engines.say(text, threading.Event())])
        return frames(soxr.resample(np.frombuffer(audio, "<i2").astype(np.float32) / 32768, engines.voice.rate, 16000))

    def rounds(dot, mark):
        return sum(s == "SPEAKING" for _, s in dot.log[mark:])

    async def over(seconds):
        """Wait until everything due has been said."""
        end = time.perf_counter() + seconds
        while timers.load() and time.perf_counter() < end:
            await asyncio.sleep(0.05)
        await asyncio.sleep(16)

    done, heard, _ = await b.ask(await say("Set a timer for ten minutes."))
    items = timers.load()
    report("a timer knows which Echo it was set on", len(items) == 1 and items[0].get("echo") == "Bedroom", f"{heard!r} {items}")
    marks = len(a.log), len(b.log)
    items[0]["at"] = time.time()
    timers._save(items)
    await over(20)
    report("it rings there and not on the other", rounds(b, marks[1]) == 3 and rounds(a, marks[0]) == 0, f"{rounds(a, marks[0])} and {rounds(b, marks[1])} rounds")

    marks = len(a.log), len(b.log)
    timers._add({"kind": "reminder", "text": "take out the trash", "at": time.time(), "repeat": ""})
    await over(20)
    report("a reminder is said on both", (rounds(a, marks[0]), rounds(b, marks[1])) == (2, 2), f"{rounds(a, marks[0])} and {rounds(b, marks[1])} rounds")

    marks = len(a.log), len(b.log)
    timers._add({"kind": "reminder", "text": "take out the trash and then water all the plants in the garden before it gets dark", "at": time.time(), "repeat": ""})
    await a.until("SPEAKING", 20, marks[0])
    await b.until("SPEAKING", 20, marks[1])
    a.wake()
    await over(20)
    report("stopping it on one stops it on both", rounds(a, marks[0]) == 1 and rounds(b, marks[1]) == 1, f"{rounds(a, marks[0])} and {rounds(b, marks[1])} rounds")

    # The other one's timer goes to the Echo that is still there.
    b.server.close()
    b.writer.transport.abort()
    await asyncio.sleep(1)
    marks = len(a.log), len(b.log)
    timers._add({"kind": "timer", "text": "tea", "seconds": 60, "at": time.time(), "repeat": "", "echo": "Bedroom"})
    await over(20)
    report("rings on the other Echo if its own is away", rounds(a, marks[0]) == 3 and not timers.load(), f"{rounds(a, marks[0])} rounds")
    report("neither got a message it can't handle", not a.problems + b.problems, str(a.problems + b.problems))
    for task in (page, *links):
        task.cancel()


async def nearest():
    """Two Echos hear one person. As on real ones, both bring the voice to the same level, so only the noise differs."""
    engines, a, link, tools, words, long = await setup(follow_up=2)
    b = await Dot().start()
    links = [link, b.connect(engines, follow_up=2, name="Bedroom")]
    a.link.others, b.link.others = [b.link], [a.link]
    await asyncio.sleep(1)
    noise = np.random.default_rng(1)

    async def say(text):
        audio = b"".join([x async for x in engines.say(text, threading.Event())])
        return soxr.resample(np.frombuffer(audio, "<i2").astype(np.float32) / 32768, engines.voice.rate, 16000)

    def heard_from(voice, distance_db):
        voice = np.concatenate([voice, np.zeros(3 * 16000, np.float32)])
        return frames(voice + noise.normal(0, 0.0008 * 10 ** (distance_db / 20), len(voice)).astype(np.float32))

    async def both(first, second, gap=0.0, wait=30, same=True):
        marks = [(len(d.log), len(d.heard)) for d in (a, b)]
        a.recorded, b.recorded = 0, int(gap * 50) if same else 0  # what was said since the wake word is not lost
        a.wake(first)
        await asyncio.sleep(gap)
        b.wake(second)
        end = time.perf_counter() + wait
        while time.perf_counter() < end and not any(s == "SPEAKING" for d, m in zip((a, b), marks) for _, s in d.log[m[0]:]):
            await asyncio.sleep(0.05)
        await asyncio.sleep(1)
        for dot in (a, b):
            await dot.until("IDLE", 20, len(dot.log) - 1)
        await asyncio.sleep(4)  # past the follow-up
        return ["; ".join(d.heard[m[1]:]) for d, m in zip((a, b), marks)], [
            [s for _, s in d.log[m[0]:]] for d, m in zip((a, b), marks)]

    time_please, day_please = await say("What time is it?"), await say("What day is it today?")
    for name, near_a, gap in (("the first is nearer", True, 0), ("the second is nearer", False, 0),
                              ("the nearer one wakes later", False, 0.6), ("the farther one wakes later", True, 0.6)):
        near, far = heard_from(time_please, 0), heard_from(time_please, 18)
        heard, logs = await both(near if near_a else far, far if near_a else near, gap)
        winner, loser = (0, 1) if near_a else (1, 0)
        report(name, "time" in heard[winner].lower() and not heard[loser], f"{heard}")
        report("  the other goes dark without a word", "SPEAKING" not in logs[loser] and logs[loser][-1] == "IDLE"
               and "asked to continue" not in logs[loser], f"{logs[loser]}")
        report("  and only the one that answered listens on", logs[winner].count("asked to continue") == 1, f"{logs[winner]}")

    # A very short request can be over before the other Echo has even recognised the wake word.
    a.recorded = b.recorded = None
    marks = len(a.heard), len(b.heard), len(b.log)
    a.wake(heard_from(time_please, 0))
    await asyncio.sleep(1.0)
    b.wake(heard_from(time_please, 18))
    await b.until("IDLE", 10, marks[2])
    await a.quiet(0)
    await asyncio.sleep(4)
    report("the other wakes when one is answering already", len(a.heard) == marks[0] + 1 and len(b.heard) == marks[1]
           and "SPEAKING" not in [s for _, s in b.log[marks[2]:]], f"{a.heard[marks[0]:]} {b.heard[marks[1]:]}")

    # One that heard no speech must not hold the other back, and neither must one that is away.
    heard, _ = await both(heard_from(time_please, 0), heard_from(np.zeros(16000, np.float32), 18))
    report("the other heard only noise", "time" in heard[0].lower() and not heard[1], f"{heard}")
    heard, _ = await both(heard_from(time_please, 0), heard_from(day_please, 0), gap=2.0, wait=40, same=False)
    await asyncio.sleep(6)
    report("two people, two seconds apart: both are answered", len(a.heard) and b.heard and "day" in b.heard[-1].lower()
           and "time" in heard[0].lower(), f"{heard[0]!r} and {b.heard[-1:]}")
    b.server.close()
    b.writer.transport.abort()
    await asyncio.sleep(1)
    done, heard, _ = await a.ask(heard_from(time_please, 18))
    report("the only one left answers, however far", done and "time" in heard.lower(), f"{heard!r}")
    report("neither got a message it can't handle", not a.problems + b.problems, str(a.problems + b.problems))
    for task in links:
        task.cancel()


async def two_dots():
    """Two Echos, "Echo" and "Office", and a way to say things to them. pitch 1.35 makes it another voice."""
    engines, a, link, tools, words, long = await setup(follow_up=2)
    b = await Dot().start()
    b.connect(engines, 2, "Office")
    a.link.others, b.link.others = [b.link], [a.link]
    await asyncio.sleep(1)

    async def spoken(text, pitch=1):
        audio = b"".join([x async for x in engines.say(text, threading.Event())])
        return frames(soxr.resample(np.frombuffer(audio, "<i2").astype(np.float32) / 32768, engines.voice.rate * pitch, 16000))

    return engines, a, b, tools, words, spoken


async def learn():
    import who as whose
    engines, a, b, tools, words, spoken = await two_dots()
    folder = home_agent.DATA / "voices"

    async def talk(dot, sentences):
        """Wake it with the first sentence and go on without the wake word. Returns the last reply."""
        clips = [await spoken(s) for s in sentences]
        count, mark = dot.follow_ups, len(dot.log)
        dot.wake(clips[0])
        for number, speech in enumerate(clips[1:], 1):
            end = time.perf_counter() + 30
            while dot.follow_ups < count + number and time.perf_counter() < end:
                await asyncio.sleep(0.02)
            if dot.follow_ups < count + number:
                return ""
            dot.audio, mark = bytearray(), len(dot.log)
            dot.mic.extend(speech)
        await dot.until("SPEAKING", 20, mark)
        await dot.quiet(mark)
        return await words(bytes(dot.audio))

    said = await talk(a, ["Set up my voice profile.", "My name is Alba.", "Yes.", *whose.HALVES[0]])
    report("first half: asks for the other Echo", "another echo" in said.lower(), repr(said))
    said = await talk(b, ["I'm ready.", *whose.HALVES[1]])
    report("second half: finished", "everything" in said.lower() and len(engines.who.known) == 1, f"{said!r}, {list(engines.who.known)}")
    report("no request was carried out", not tools and not timers.load(), str(tools))
    report("the Echos never got a message they can't handle", not a.problems + b.problems, str(a.problems + b.problems))


async def people():
    import home_settings
    import server
    home_settings.FULL_DETAILS = False  # it may be on in settings.json, and then unknown voices are kept in the activity log
    engines, a, b, tools, words, spoken = await two_dots()
    done, heard, _ = await a.ask(clip(0))
    report("no profiles: the shared conversation, as before", done and tools == ["set_lights"] and engines.agent.messages
           and not engines.people and not engines.guests)

    folder = home_agent.DATA / "voices" / "Alba"
    folder.mkdir(parents=True)
    for number, text in enumerate(("What's the weather going to be like this weekend?", "Remind me to call the dentist tomorrow.", "What time is it?")):
        sf.write(folder / f"{number}.wav", np.frombuffer(b"".join(await spoken(text)), "<i2"), 16000)
    engines.who.load()
    shared = len(engines.agent.messages)

    done, heard, _ = await a.ask(await spoken("My favourite colour is purple. Please just say okay."))
    alba = engines.people.get("Alba")
    report("a known voice has its own conversation", done and alba and "purple" in str(alba.messages) and not engines.guests
           and len(engines.agent.messages) == shared, repr(heard))
    done, heard, audio = await b.ask(await spoken("What did I say my favourite colour is?"))
    report("which goes on at the other Echo", "purple" in (await words(audio)).lower(), f"{heard!r} -> {await words(audio)!r}")

    server.GUEST_S = 8
    done, heard, audio = await a.ask(await spoken("What did I say my favourite colour is?", 1.35))
    said = await words(audio)
    guest = engines.guests.get("Echo")
    report("an unknown voice doesn't see it", done and guest and guest[0].messages and "purple" not in said.lower(), f"{heard!r} -> {said!r}")
    done, heard, audio = await a.ask(await spoken("Let's talk about penguins. How tall is the tallest kind of penguin?", 1.35))
    report("it remembers an unknown voice for a moment", len([m for m in guest[0].messages if m["role"] == "user"]) >= 2)
    await asyncio.sleep(10)
    done, heard, audio = await a.ask(await spoken("Which animal did I just ask you about?", 1.35))
    said = await words(audio)
    report("and then forgets", done and "penguin" not in said.lower() and "penguin" not in str(guest[0].messages), f"{heard!r} -> {said!r}")

    saved = [p.relative_to(home_agent.DATA).as_posix() for p in home_agent.DATA.rglob("*.json*")]
    kept = (home_agent.DATA / "history" / "alba.jsonl").read_text(encoding="utf-8")
    report("only the known voice is saved", kept.count("\n") == 2 and "purple" in kept and "penguin" not in "".join(
        p.read_text(encoding="utf-8") for p in home_agent.DATA.rglob("*.json*")), str(saved))
    again = await asyncio.to_thread(Engines, "echo-test")
    report("after a restart it goes on", "purple" in str(again.agent_for("Alba", "Echo").messages))
    report("the Echos never got a message they can't handle", not a.problems + b.problems, str(a.problems + b.problems))


async def private():
    """The whole way with the model: the email is read out for the known voice only."""
    import google_tools
    engines, a, b, tools, words, spoken = await two_dots()
    folder = home_agent.DATA / "voices" / "Alba"
    folder.mkdir(parents=True)
    for number, text in enumerate(("What's the weather going to be like this weekend?", "Remind me to call the dentist tomorrow.", "What time is it?")):
        sf.write(folder / f"{number}.wav", np.frombuffer(b"".join(await spoken(text)), "<i2"), 16000)
    engines.who.load()
    google_tools.FOLDER, read = home_agent.DATA / "google", []
    google_tools.save_sign_in({"refresh_token": "made-up", "scopes": []}, "Alba")
    head = {"internalDate": str(int(time.time() * 1000)), "snippet": "The plumber is coming on Friday.", "payload": {"headers": [
        {"name": "From", "value": "Pat"}, {"name": "Subject", "value": "Plumber on Friday"}]}}

    def made_up(url, scope, **query):
        read.append(url)
        return {"messages": [{"id": "1"}]} if url == google_tools.MESSAGES else head

    google_tools._get = made_up
    for name, pitch, allowed in (("known", 1, True), ("unknown", 1.35, False)):
        read.clear()
        done, heard, audio = await a.ask(await spoken("Do I have any new emails? Tell me who they are from.", pitch))
        said = (await words(audio)).lower()
        report(f"email for {name} voice: {'read' if allowed else 'refused'}", done and bool(read) == allowed
               and ("plumber" in said or re.search(r"\bpat\b", said) is not None) == allowed, f"{heard!r} -> {said!r}")

    # short follow-ups, made unclear by asking for a likeness that nothing reaches
    import who as whose
    usual, said_before = whose.SURE, len(engines.people["Alba"].messages)
    await a.ask(await spoken("Good, let's go on with something else. What time is it now?"))
    left = a.link.trusted_until - time.monotonic()
    report("a recognised sentence is trusted for a minute after its answer", 50 < left <= 60, left)
    whose.SURE = 0.99
    read.clear()
    await a.ask(await spoken("Check my email."))
    after = a.link.trusted_until - time.monotonic()
    report("a short one after it still opens the email", read and a.link.person == "Alba")
    report("without starting the minute again", after < left, (left, after))
    count = len(engines.people["Alba"].messages)
    await a.ask(await spoken("Turn on the kitchen lights."))
    report("and a light command stays in the same conversation", len(engines.people["Alba"].messages) > count and not engines.guests.get("Echo", [None])[0] is None
           and "kitchen" in str(engines.people["Alba"].messages[count:]).lower())
    a.link.trusted_until = time.monotonic() - 1
    read.clear()
    await a.ask(await spoken("Check my email."))
    report("once the time is over, it doesn't", not read and a.link.person is None)
    whose.SURE = usual
    await a.ask(await spoken("Let me try again. What time is it at the moment?"))
    read.clear()
    await a.ask(await spoken("Check my email and read the newest one to me.", 1.35))
    report("another voice ends it at once", not read and a.link.person is None)
    report("the Echos never got a message they can't handle", not a.problems + b.problems, str(a.problems + b.problems))


async def routines():
    import json as j
    from alerts import Alerts
    engines, a, b, tools, words, spoken = await two_dots()
    folder = home_agent.DATA / "routines"
    folder.mkdir(parents=True)
    (folder / "night.json").write_text(j.dumps({"name": "Good night", "steps": [{"do": "turn off the kitchen lights"}, {"say": "Sleep well."}]}))
    done, heard, audio = await a.ask(await spoken("Good night."))
    said = await words(audio)
    report("a phrase starts a routine", done and "sleep well" in said.lower() and not engines.agent.messages[0]["content"][0]["text"] == "", f"{heard!r} -> {said!r}")
    alerts = Alerts(engines.voice.rate, [a.link, b.link])
    name = b.link.name
    timed = {"name": "Briefing", "speak_on": name, "steps": [{"ask": "In one short sentence, what is the capital of France?"}, {"say": "That was your briefing."}]}
    before = len(a.audio), len(b.audio)
    await engines.tell_due(timed, alerts, *await engines.run_due(timed))
    said = (await words(b.audio)).lower()
    report("a timed one speaks on its own Echo only", "paris" in said and "briefing" in said and len(a.audio) == before[0], repr(said))
    report("the Echos never got a message they can't handle", not a.problems + b.problems, str(a.problems + b.problems))


async def researching():
    import looking
    import web_pages
    import web_search
    from alerts import Alerts
    engines, a, b, tools, words, spoken = await two_dots()
    engines.looking.alerts = Alerts(engines.voice.rate, [a.link, b.link])
    pages = {"https://www.northwind.example/": "<h1>Northwind</h1><p>" + "We make routers. " * 30 + "</p><a href='/firmware'>Firmware downloads</a>",
             "https://www.northwind.example/firmware": "<h1>Firmware for the Northwind 700</h1><p>5.1.4, stable, December 2, 2026</p><p>5.1.2, stable, August 30, 2026</p>" + "<p>Keep your settings.</p>" * 20}

    def fetch(url):
        time.sleep(3)
        if url not in pages:
            raise web_pages.CantOpen("the page isn't there")
        return url, "text/html", pages[url].encode()

    web_pages.fetch = fetch
    web_search.find = lambda *_, **__: {"answer": "", "results": [{"url": "https://www.northwind.example/", "title": "Northwind routers", "content": "Firmware and manuals for every Northwind router."}]}
    looking.WAIT_S = 4
    looking.Asked.__init__.__defaults__ = tuple(4 if d == 15 else d for d in looking.Asked.__init__.__defaults__)
    question = await spoken("Look on the web. What is the newest firmware version for the Northwind seven hundred router?")
    done, heard, audio = await a.ask(question)
    said = (await words(audio)).lower()
    report("it says that it goes on looking", done and "research" in str(engines.agent.messages) and "5.1.4" not in said and any(w in said for w in ("look", "back", "background", "let you know", "tell you")), f"{heard!r} -> {said!r}")
    going = len(engines.looking.jobs)
    before = len(a.audio), len(b.audio)
    began = time.perf_counter()
    done, heard, audio = await b.ask(await spoken("What is the capital of France?"))
    report("meanwhile another question works", going == 1 and done and "paris" in (await words(audio)).lower(), f"{going} going, {time.perf_counter() - began:.1f} s with the speaking")
    for _ in range(600):
        await asyncio.sleep(0.1)
        if not engines.looking.jobs and len(a.audio) > before[0] and a.state == "IDLE" and not a.link.occupied:
            break
    await asyncio.sleep(1)
    said = (await words(a.audio)).lower()
    report("then the answer comes, on the Echo where it was asked", re.search(r"5\.1\.4|five point one point four|5 point 1 point 4|51\.4", said) and "firmware" in said, repr(said))
    done, heard, audio = await a.ask(await spoken("What was that version number again?"))
    said = (await words(audio)).lower()
    report("and it can be asked about", done and re.search(r"5\.1\.4|five point one point four|5 point 1 point 4|51\.4", said), f"{heard!r} -> {said!r}")
    report("the Echos never got a message they can't handle", not a.problems + b.problems, str(a.problems + b.problems))


def _keep_count(link):
    """Start listening as if this were the tenth follow-up in a row."""
    original = link.start_listening

    async def start_listening(following=False):
        await original(following)
        link.follow_ups = 10

    return start_listening


if __name__ == "__main__":
    part = {"talking": talking, "waiting": waiting, "trouble": trouble, "followup": followup, "alerts": alerts, "two": two, "nearest": nearest, "learn": learn, "people": people, "routines": routines, "private": private, "research": researching}[sys.argv[1]]
    asyncio.run(asyncio.wait_for(part(), 280))
    print(f"{failures} failed", flush=True)
