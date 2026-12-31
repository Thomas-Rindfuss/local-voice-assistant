"""Talk to a voice server the way the page does, using the recorded phrases.

Starts its own temporary server, so your saved conversation, timers and Echo are left alone.
Needs Muse Glimmer running and the clips made by test_tts.py.
"""

import asyncio
import json
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parents[2] / "agent")]

import uvicorn

import fake_hue
import google_tools
import home_agent
import home_settings
import server
import tasks
import timers

PORT = 8091
URL, ORIGIN = f"ws://127.0.0.1:{PORT}/ws", f"http://localhost:{PORT}"
PHRASES = Path(__file__).parent / "phrases"
FRAME = 512
QUIET = np.zeros(FRAME, "<i2").tobytes()


def clip(number):
    audio, rate = sf.read(PHRASES / f"{number:02d}.wav", dtype="float32")
    audio = soxr.resample(audio, rate, 16000)
    audio = np.pad(audio, (0, -len(audio) % FRAME))
    return [(np.clip(f, -1, 1) * 32767).astype("<i2").tobytes() for f in audio.reshape(-1, FRAME)]


def start_server():
    home_agent.DATA = Path(tempfile.mkdtemp(prefix="page-test-"))
    tasks.FOLDER = home_agent.DATA / "assistant"
    timers.FILE = home_agent.DATA / "timers.json"
    home_settings.FILE = home_agent.DATA / "settings.json"
    home_settings.FILE.write_text("{}")
    google_tools.FOLDER, google_tools.TOKEN_FILE = home_agent.DATA / "google", home_agent.DATA / "google" / "token.bin"
    fake_hue.install()
    server.load_settings = lambda: []
    server.ORIGINS = {ORIGIN}
    running = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=running.run, daemon=True).start()
    while not running.started:
        time.sleep(0.2)
    return running


class Page:
    """Sends microphone frames in real time and pretends to play the replies."""

    def __init__(self, ws):
        self.ws, self.events, self.queue = ws, [], []
        self.play_until, self.ended, self.audio_bytes = 0, 0, 0
        self.tasks = [asyncio.create_task(self.microphone()), asyncio.create_task(self.listen())]

    async def microphone(self):
        next_at = time.perf_counter()
        while True:
            await self.ws.send(self.queue.pop(0) if self.queue else QUIET)
            if self.ended and time.perf_counter() > self.play_until:
                await self.ws.send(json.dumps({"type": "played", "turn": self.ended}))
                self.ended = 0
            next_at += FRAME / 16000
            await asyncio.sleep(max(0, next_at - time.perf_counter()))

    async def listen(self):
        async for m in self.ws:
            now = time.perf_counter()
            if isinstance(m, bytes):
                self.audio_bytes += len(m) - 4
                self.play_until = max(self.play_until, now) + (len(m) - 4) / 2 / 24000
                self.events.append((now, {"type": "audio", "turn": struct.unpack("<I", m[:4])[0]}))
                continue
            m = json.loads(m)
            self.events.append((now, m))
            if m["type"] == "reply_end":
                self.ended = m["turn"]
            if m["type"] == "interrupt":
                self.play_until, self.ended = 0, 0

    async def until(self, check, seconds=25):
        start, end = len(self.events), time.perf_counter() + seconds
        while time.perf_counter() < end:
            if any(check(m) for _, m in self.events[start:]):
                return True
            await asyncio.sleep(0.02)
        return False

    def since(self, mark, kind):
        return [m for _, m in self.events[mark:] if m["type"] == kind]


is_listening = lambda m: m["type"] == "state" and m["state"] == "listening"
is_speaking = lambda m: m["type"] == "state" and m["state"] == "speaking"


def report(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


async def say(page, number):
    mark = len(page.events)
    page.queue += clip(number)
    done = await page.until(is_listening, 30)
    heard = " ".join(m["text"] for m in page.since(mark, "you"))
    reply = "".join(m["text"] for m in page.since(mark, "reply"))
    tools = [m["name"] for m in page.since(mark, "tool")]
    delay = [m["ms"] for m in page.since(mark, "timing")]
    return done, heard, reply, tools, delay[0] / 1000 if delay else None, bool(page.since(mark, "partial"))


async def main():
    for origin in ("https://example.com", None):
        try:
            async with connect(URL, origin=origin) as ws:
                await ws.recv()
            report(f"refuses other websites ({origin})", False)
        except InvalidStatus as e:
            report(f"refuses other websites ({origin})", e.response.status_code == 403)

    async with connect(URL, origin=ORIGIN, max_size=None) as ws:
        page = Page(ws)
        await asyncio.sleep(1.5)
        report("stays quiet in silence", not page.since(0, "you"))

        done, heard, reply, tools, delay, live = await say(page, 0)
        report("spoken command uses the tool", done and tools == ["set_lights"], f"{heard!r} -> {reply!r} {delay}s, live text {live}")
        done, heard, reply, tools, delay, _ = await say(page, 3)
        report("spoken question", done and any(n in reply for n in ("38", "23", "24", "two hundred")), f"{heard!r} -> {reply!r} {delay}s")
        done, heard, reply, tools, delay, _ = await say(page, 4)
        report("follow-up remembers the topic", done and "million" in reply, f"{heard!r} -> {reply!r} {delay}s")
        done, heard, reply, tools, delay, _ = await say(page, 9)
        report("weather (check it doesn't guess)", done and bool(reply), f"-> {reply!r} {delay}s")

        # Interrupt by voice.
        await ws.send(json.dumps({"type": "text", "text": "Tell me about the history of the Moon landings in six sentences."}))
        await page.until(is_speaking)
        await asyncio.sleep(1.5)
        mark, started = len(page.events), time.perf_counter()
        old = max(m["turn"] for _, m in page.events if m["type"] == "audio")
        page.queue += clip(0)
        cut = await page.until(lambda m: m["type"] == "interrupt", 5)
        cut_after = time.perf_counter() - started
        await page.until(is_listening, 30)
        first = next((i for i, (_, m) in enumerate(page.events) if i >= mark and m["type"] == "interrupt"), len(page.events))
        late = sum(m["type"] == "audio" and m["turn"] == old for _, m in page.events[first + 1:])
        report("talking over it interrupts", cut and late <= 1 and page.since(mark, "tool") != [],
               f"stopped after {cut_after:.2f}s, heard {[m['text'] for m in page.since(mark, 'you')]}")

        # Push to talk: ends on release, without waiting for a pause.
        await ws.send(json.dumps({"type": "settings", "pause": "normal", "push_to_talk": True}))
        mark = len(page.events)
        page.queue += clip(5)
        await asyncio.sleep(3)
        ignored = not page.since(mark, "you")
        await ws.send(json.dumps({"type": "talk", "down": True}))
        page.queue += clip(5)
        while page.queue:
            await asyncio.sleep(0.02)
        await ws.send(json.dumps({"type": "talk", "down": False}))
        await page.until(is_listening, 30)
        delay = [m["ms"] for m in page.since(mark, "timing")]
        report("push to talk", ignored and len(page.since(mark, "you")) == 1,
               f"{[m['text'] for m in page.since(mark, 'you')]} -> {''.join(m['text'] for m in page.since(mark, 'reply'))!r} {delay} ms")

        # A reminder, said unasked, once.
        mark = len(page.events)
        timers._add({"kind": "reminder", "text": "stretch", "at": time.time() + 1, "repeat": ""})
        done = await page.until(is_listening, 15)
        await asyncio.sleep(1)  # it is crossed off just after it has played
        said = "".join(m["text"] for m in page.since(mark, "reply"))
        report("says a reminder", done and "stretch" in said and len(page.since(mark, "audio")) > 1 and not timers.load(), repr(said))
        for t in page.tasks:
            t.cancel()


if __name__ == "__main__":
    running = start_server()
    asyncio.run(main())
    running.should_exit = True
