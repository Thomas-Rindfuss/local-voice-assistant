"""Test the Echo connector against a simulated Echo Dot.

    python tests/test_echo.py talking      commands, questions, silence, interruptions
    python tests/test_echo.py trouble      dropouts, two requests at once, model off
    python tests/test_echo.py alerts       timers and reminders said unasked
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
import home_agent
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
        self.confirms = True  # says when it has finished playing

    def connect(self, engines, follow_up=0):
        self.link = EchoLink(engines, "127.0.0.1", self.port, follow_up=follow_up)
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
        self.burst = len(self.mic) if self.mic else 0  # what it already recorded goes out at once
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
    timers.FILE = home_agent.DATA / "timers.json"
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
    dot.wake(clip(3))
    await dot.until("SPEAKING", 30, mark)
    await asyncio.sleep(1)
    cut = len(dot.log)
    dot.wake()
    await dot.until("LISTENING", 10, cut)
    await asyncio.sleep(0.5)
    report("interrupting still works", dot.state == "LISTENING" and dot.follow_ups == count)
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
    from alerts import Alerts, GAP_S

    engines, dot, link, tools, words, long = await setup()
    GAP_S.update(timer=2, reminder=2)
    page = asyncio.create_task(Alerts(engines.voice.rate, dot.link, quick=engines.quick).run())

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


def _keep_count(link):
    """Start listening as if this were the tenth follow-up in a row."""
    original = link.start_listening

    async def start_listening(following=False):
        await original(following)
        link.follow_ups = 10

    return start_listening


if __name__ == "__main__":
    part = {"talking": talking, "trouble": trouble, "followup": followup, "alerts": alerts}[sys.argv[1]]
    asyncio.run(asyncio.wait_for(part(), 200))
    print(f"{failures} failed", flush=True)
