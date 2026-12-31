"""Connects an Echo Dot running echo-dot-assist (Wyoming mode) to the voice agent.

The Echo hears its wake word and streams what follows. This PC works out when you have
finished, asks the agent and streams the spoken reply back. This side makes the connection,
so nothing on this PC is opened to the network.

To turn it on, create echo.json next to this file:  {"host": "192.168.1.30"}
For several:  {"echos": [{"name": "Kitchen", "host": "192.168.1.30"}, {"name": "Bedroom", "host": "192.168.1.31"}]}

How the Echo behaves (from its source, src/hassmic/main.c and proto_wyoming.c):
- It streams until it gets a transcript or an error, so every request must end with one.
- After a transcript it waits for a reply, so there must always be audio or an error.
- If you interrupt a reply, it goes quiet but doesn't tell us. It starts listening only when
  that audio's audio-stop arrives. So a long reply is sent in parts, each as fast as it is
  made and each with its own audio-stop, and the next part waits until the last has played.
- After a reply, "continue-conversation" makes it listen again without the wake word. That is our
  own addition to its software; an Echo without it ignores the message and simply stays quiet.
- Echos can agree among themselves which one answers, but only with Home Assistant, not over
  Wyoming. So that choice is made here: see nearest().
"""

import asyncio
import contextlib
import json
import logging
import re
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

import home_settings
from speech import (
    CHECK_MS, MAX_SPEECH_MS, MS, PAUSES, WINDOW, Announcements, SentenceSplitter, SpeechDetector, Waiting, in_sentences, speakable,
)

SETTINGS = Path(__file__).resolve().parent / "echo.json"
PORT = 16700
NO_SPEECH_MS = 7_000  # give up if nothing is said after the wake word
NO_AUDIO_S = 4  # the microphone stream stopped mid-request, e.g. the mute button
REPLY_S = 45  # give up if no reply has started by then
PING_S, DEAD_S = 5, 15  # the Echo can look connected after dropping off the Wi-Fi
MAX_HEADER, MAX_PAYLOAD = 64 * 1024, 1 << 20
MAX_TEXT = 1500  # the Echo drops the connection if a message is over 8 KB
CUT_S = 0.4  # after the wake word cuts off a reply, how long to wait for the new request before going on speaking
MORE_S = 0.15  # nothing more to play for this long: tell the Echo that the rest is still coming
NEVER_MIND = {"stop", "cancel", "never mind", "nevermind", "be quiet"}
FOLLOW_UP_S = 5  # how long to listen again after a reply; "follow_up": 0 in echo.json turns it off
MAX_FOLLOW_UPS = 10  # in a row, so a TV can't keep the conversation going for ever
LEAD_IN_MS = 800  # the silence the Echo puts in front of every request
CONVERSATION_OVER = {"thanks", "thank you", "no thanks", "no thank you", "thats all", "thats it", "im good", "goodbye", "bye"}
SAME_WAKE_S = 1.5  # Echos woken this close together heard the same person
SAME_PERSON_S = home_settings.VOICES["same_person_seconds"]  # after a clearly recognised voice, an unclear one is the same person's for this long
SORRY = "Sorry, I can't reach the assistant right now."

log = logging.getLogger("voice.echo")


def load_settings():
    """The settings of each Echo. Empty if none is set up. "pause" and "follow_up" can be set for all of them or for each."""
    if not SETTINGS.exists():
        return []
    try:
        shared = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
        found = []
        for number, own in enumerate(shared.get("echos") or [shared], 1):
            settings = {**shared, **own}
            host, port = settings["host"].strip(), int(settings.get("port", PORT))
            pause = settings.get("pause", "normal")
            follow_up = float(settings.get("follow_up", FOLLOW_UP_S))
            name = str(own.get("name") or ("Echo" if own is shared else f"Echo {number}")).strip()
            if not host or pause not in PAUSES or not 0 <= follow_up <= 30:
                raise ValueError("host is empty, pause is unknown or follow_up isn't 0 to 30 seconds")
            if any(name == f["name"] or (host, port) == (f["host"], f["port"]) for f in found):
                raise ValueError("two Echos have the same name or address")
            found.append({"host": host, "port": port, "pause": pause, "follow_up": follow_up, "name": name})
        return found
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"echo.json isn't valid, so no Echo is used: {e!r}", flush=True)
        return []


async def read_event(reader):
    """Read one Wyoming message: (type, data, payload)."""
    header = json.loads(await reader.readuntil(b"\n"))
    if not isinstance(header, dict):
        raise ValueError("not a Wyoming message")
    data_size, payload_size = int(header.get("data_length") or 0), int(header.get("payload_length") or 0)
    if not 0 <= data_size <= MAX_HEADER or not 0 <= payload_size <= MAX_PAYLOAD:
        raise ValueError("message too large")
    data = dict(header.get("data") or {})
    if data_size:
        data.update(json.loads(await reader.readexactly(data_size)))
    return header["type"], data, await reader.readexactly(payload_size) if payload_size else b""


class EchoLink:
    def __init__(self, engines, host, port=PORT, pause="normal", follow_up=0, name="Echo"):
        self.engines, self.host, self.port, self.pause, self.name = engines, host, port, pause, name
        self.follow_up, self.follow_ups = follow_up, 0  # seconds, and how many in a row so far
        self.detector = SpeechDetector()
        self.writer, self.lock = None, asyncio.Lock()
        self.reply, self.stop = None, threading.Event()
        self.listening = False
        self.others = []  # the other Echos, which may hear the same person
        self.woke = None  # when the wake word was heard, or None for a follow-up
        self.took = None  # the wake word it last answered
        self.person, self.trusted_until = None, 0  # whose voice it heard last, and how long an unclear one is still theirs
        self.requests = 0  # how many times someone has started talking to it
        self.played = asyncio.Event()  # the Echo finished playing the last part

    async def run(self):
        """Stay connected for as long as the server runs."""
        wait = 1
        while True:
            try:
                reader, self.writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port, limit=MAX_HEADER), 5
                )
                print(f"{self.name} connected.", flush=True)
                wait = 1
                await self.serve(reader)
            except (OSError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError, ValueError, KeyError) as e:
                if wait == 1:
                    log.warning("%s not connected (%r), trying again", self.name, e)
            except Exception:  # whatever else goes wrong, keep the Echo working
                log.exception("the Echo connection failed, trying again")
            finally:
                await self.close()
            await asyncio.sleep(wait)
            wait = min(wait * 2, 15)

    async def close(self):
        self.listening = False
        self.stop.set()
        self.played.set()
        if self.writer:
            self.writer.close()
            self.writer = None
        if self.reply:
            await asyncio.wait([self.reply], timeout=10)

    async def send(self, kind, data=None, payload=b""):
        writer = self.writer
        if writer is None:
            raise ConnectionResetError("no Echo connected")
        body = json.dumps(data, ensure_ascii=False).encode() if data else b""
        header = {"type": kind, "version": "1.5.4"}
        if body:
            header["data_length"] = len(body)
        if payload:
            header["payload_length"] = len(payload)
        async with self.lock:
            writer.write(json.dumps(header).encode() + b"\n" + body + payload)
            await writer.drain()

    async def serve(self, reader):
        self.last_heard = time.monotonic()
        await self.send("describe")
        await self.send("run-satellite")
        async with asyncio.TaskGroup() as tasks:
            watching = tasks.create_task(self.watch())
            try:
                while True:
                    kind, data, payload = await read_event(reader)
                    self.last_heard = time.monotonic()
                    await self.on_event(kind, data, payload)
            except (OSError, EOFError, asyncio.LimitOverrunError, ValueError, KeyError) as e:
                log.warning("%s connection ended: %r", self.name, e)
            finally:
                watching.cancel()

    async def watch(self):
        """Notice a dead connection, and a request whose microphone stream stopped."""
        pinged = 0
        while True:
            await asyncio.sleep(0.5)
            now = time.monotonic()
            try:
                if now - self.last_heard > DEAD_S:
                    raise ConnectionResetError("the Echo stopped answering")
                if self.listening and now - self.last_audio > NO_AUDIO_S:
                    await self.nothing_said()
                if now - pinged > PING_S:
                    pinged = now
                    await self.send("ping")
            except OSError as e:
                log.warning("%s connection lost: %r", self.name, e)
                if self.writer:
                    self.writer.transport.abort()  # ends the read in serve()
                return

    async def on_event(self, kind, data, payload):
        if kind == "audio-chunk":
            if self.listening:
                await self.on_audio(payload)
        elif kind == "run-pipeline":
            await self.start_listening(bool(data.get("follow_up")))
        elif kind == "played":
            self.played.set()
        elif kind == "ping":
            await self.send("pong")

    # ---- listening ----

    async def start_listening(self, following=False):
        self.follow_ups = self.follow_ups + 1 if following else 0
        self.requests += 1
        self.patience = self.follow_up * 1000 + LEAD_IN_MS if following else NO_SPEECH_MS
        self.stop.set()  # drop the rest of the last reply
        self.played.set()
        self.detector.reset()
        self.leftover = np.zeros(0, np.float32)
        self.before, self.recent = deque(maxlen=20), deque(maxlen=5)
        self.speech, self.in_speech = [], False
        self.woke = None if following else time.monotonic()
        self.levels, self.voiced = [], []  # how loud each moment was, and those with speech in them
        self.silence, self.waited, self.finished = 0, 0, None
        self.last_audio, self.listening = time.monotonic(), True

    async def nothing_said(self):
        self.listening = False
        await self.send("error", {"text": "Nothing was said", "code": "stt-no-text-recognized"})

    async def on_audio(self, payload):
        self.last_audio = time.monotonic()
        samples = np.frombuffer(payload[: len(payload) // 2 * 2], "<i2").astype(np.float32) / 32768
        self.leftover = np.concatenate([self.leftover, samples])
        while self.listening and len(self.leftover) >= WINDOW:
            window, self.leftover = self.leftover[:WINDOW], self.leftover[WINDOW:]
            await self.on_window(window)

    async def on_window(self, window):
        chance = self.detector(window)
        level = float(np.sqrt(np.mean(window**2)))
        if level > 1e-5:  # not the made-up silence in front
            self.levels.append(level)
            if chance > 0.5:
                self.voiced.append(level)
        if not self.in_speech:
            self.before.append(window)
            self.recent.append(chance > 0.5)
            self.waited += MS
            if sum(self.recent) >= 3:
                self.in_speech, self.speech = True, list(self.before)
            elif self.waited >= self.patience:
                await self.nothing_said()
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
            if not await self.nearest():
                return
            self.listening = False
            await self.send("voice-stopped")  # the light ring shows it's thinking
            previous, self.stop = self.reply, threading.Event()
            following = self.follow_ups > 0
            ended = time.perf_counter() - self.silence / 1000
            self.reply = asyncio.create_task(
                self.answer(previous, np.concatenate(self.speech), self.stop, ended, following)
            )

    def clearness(self):
        """How far the voice stands out from the room's noise, in dB. Loudness alone says nothing about
        distance, because each Echo turns its microphone up until speech has the same level."""
        if len(self.voiced) < 3:
            return 0.0
        return 20 * float(np.log10(np.median(self.voiced) / np.percentile(self.levels, 10)))

    async def nearest(self):
        """If several Echos heard the same person, keep the one that heard them best. True if that is this one.

        It is decided when the first of them has heard the whole request, so nobody waits for it."""
        def same(wake):
            return self.woke is not None and wake is not None and abs(wake - self.woke) < SAME_WAKE_S

        if any(same(o.took) for o in self.others):  # another one is answering already
            await self.nothing_said()
            return False
        rivals = [o for o in self.others if o.listening and same(o.woke)]
        if not rivals:
            self.took = self.woke
            return True
        clear = {link: link.clearness() for link in (self, *rivals)}
        best = max(clear, key=clear.get)
        print(f"{best.name} answers: " + ", ".join(f"{link.name} {db:.0f} dB" for link, db in clear.items()), flush=True)
        losers = [link for link in clear if link is not best]
        for link in losers:
            link.listening = False
        for link in losers:
            try:
                await link.nothing_said()  # its ring goes dark, without a sound
            except OSError:
                pass  # it just went away
        if best is self:
            self.took = self.woke
        return best is self

    # ---- timers and reminders ----

    @property
    def occupied(self):
        return self.listening or (self.reply is not None and not self.reply.done())

    async def announce(self, text, sound):
        """Say something unasked. True if someone stopped it, False if it played out, None if it wasn't said."""
        if self.writer is None or self.occupied:
            return None
        writer, self.stop, sentences = self.writer, threading.Event(), asyncio.Queue()
        stop = self.stop
        for sentence in (sound, *in_sentences(text), None):
            sentences.put_nowait(sentence)
        self.reply = asyncio.create_task(self.speak(sentences, stop, None))
        played = await self.reply
        if self.writer is not writer or not played:
            return None  # the Echo dropped off the Wi-Fi part way
        return stop.is_set()

    # ---- replying ----

    async def answer(self, previous, audio, stop, ended, following=False):
        try:
            if previous:
                await asyncio.wait([previous])
            who, person, sure = self.engines.who, None, False
            if who and who.known:
                current = self.person if time.monotonic() < self.trusted_until else None
                text, (person, found, sure) = await asyncio.gather(
                    self.engines.transcribe(audio), asyncio.to_thread(who.identify, audio, current))
                print(f"{self.name} voice: {found}", flush=True)
                self.engines.heard_as[self.name] = found
                if person != self.person:  # somebody else, or it can't tell any more
                    self.person, self.trusted_until = person, 0
            else:
                text = await self.engines.transcribe(audio)
            if stop.is_set():
                return  # a new request has taken its place, and a transcript now would end that one's listening
            if who and text.strip():
                connected = 1 + sum(o.writer is not None for o in self.others)
                lesson = await asyncio.to_thread(who.learn, self.name, audio, text, connected)
                if stop.is_set():
                    return
                if lesson:
                    await self.send("transcript", {"text": text[:MAX_TEXT]})
                    if await self.say(lesson[0], stop) and lesson[1] and self.follow_up:
                        await self.send("continue-conversation")
                    return
            plain = re.sub(r"[^\w\s]", "", text).strip().lower()
            routines = self.engines.routines
            if not plain or plain in NEVER_MIND or (following and plain in CONVERSATION_OVER and not (routines and routines.match(text))):
                if routines:
                    routines.forget(self.name)
                if self.engines.by_voice:
                    self.engines.by_voice.forget(self.name)
                await self.send("error", {"text": "Nothing to do", "code": "stt-no-text-recognized"})
                return
            await self.send("transcript", {"text": text[:MAX_TEXT]})
            began = time.monotonic()
            answered = False
            try:
                answered = await self.reply_to(text, stop, ended, following)
            finally:
                if self.engines.by_voice and (not answered or stop.is_set()):
                    self.engines.by_voice.forget(self.name)  # it may not have been heard to the end
                self.engines.told(self.name, answered and not stop.is_set())
            if sure:
                self.trusted_until = time.monotonic() + SAME_PERSON_S
            else:
                self.trusted_until += time.monotonic() - began  # answering doesn't use up the time
            self.engines.replied(self.name)
            if answered and not stop.is_set() and self.follow_up and self.follow_ups < MAX_FOLLOW_UPS:
                await self.send("continue-conversation")
        except OSError:
            stop.set()  # the Echo went away
        except Exception:
            log.exception("Echo request failed")
            if stop.is_set():
                return
            stop.set()
            try:
                await self.send("error", {"text": "Request failed", "code": "failed"})
            except OSError:
                pass

    async def say(self, words, stop):
        """Say these words as the reply. True if they were played to the end."""
        sentences = asyncio.Queue()
        sentences.put_nowait(words)
        sentences.put_nowait(None)
        return await self.speak(sentences, stop, None) and not stop.is_set()

    async def reply_to(self, text, stop, ended, following=False):
        """Ask the agent and speak its reply. True if the whole reply was played."""
        sentences, splitter, announcements = asyncio.Queue(), SentenceSplitter(), Announcements(self.engines.will_look)

        def say(found):
            for sentence in found:
                for kept in announcements.add(sentence):
                    sentences.put_nowait(kept)

        speaker = asyncio.create_task(self.speak(sentences, stop, ended))
        failed = False
        try:
            async with self.engines.agent_lock:
                agent = await asyncio.to_thread(self.engines.agent_for, self.person, self.name, following)
                async for event in self.engines.ask(text, stop, wake_word=not following, place=self.name, agent=agent):
                    if stop.is_set():
                        continue  # let the agent wind down cleanly
                    if "data" in event:
                        say(splitter.add(event["data"]))
                    start = event.get("event", {}).get("contentBlockStart", {}).get("start", {})
                    if tool := start.get("toolUse"):
                        say(splitter.flush())
                        for line in announcements.tool_started(tool["name"]):
                            sentences.put_nowait(line)
        except Exception:
            log.exception("reply failed")
            failed = True
        finally:
            if failed:
                sentences.put_nowait(SORRY)
            else:
                say(splitter.flush())
                for sentence in announcements.flush():
                    sentences.put_nowait(sentence)
            sentences.put_nowait(None)
            played = await speaker
        return played and not failed

    async def speak(self, sentences, stop, ended):
        """Make the audio for each sentence, while send_parts() sends it. True if it was all played."""
        ready, news = deque(), asyncio.Event()  # each entry: [audio so far, finished, only fills the time]
        sender, before = asyncio.create_task(self.send_parts(ready, news, stop, ended)), []
        while (sentence := await sentences.get()) is not None:
            if isinstance(sentence, bytes):  # a sound to play just before the next sentence
                before = [sentence]
                continue
            text = speakable(sentence)
            if not text or stop.is_set():
                continue
            text = Waiting(text) if isinstance(sentence, Waiting) else text
            entry, before = [deque(before), False, isinstance(sentence, Waiting)], []
            ready.append(entry)
            news.set()
            async for audio in self.engines.say(text, stop):
                entry[0].append(audio)
                news.set()
            entry[1] = True
            news.set()
        ready.append(None)
        news.set()
        return await sender

    async def send_parts(self, ready, news, stop, ended):
        sound = {"rate": self.engines.voice.rate, "width": 2, "channels": 1}
        started, played, coming = False, True, False

        async def more():
            news.clear()
            await news.wait()

        try:
            async with asyncio.timeout(REPLY_S) as limit:
                while True:
                    while not ready:
                        await more()
                    if ready[0] is None:
                        if coming and not stop.is_set():
                            await self.send("reply-over")
                        break
                    size = 0
                    # Sentences that are already made go in the same part, so there are few joins.
                    while ready and ready[0] and (not size or ready[0][1]):
                        chunks, _, waiting = entry = ready[0]
                        while chunks or not entry[1]:
                            if not chunks:
                                await more()
                                continue
                            audio = chunks.popleft()
                            if stop.is_set():
                                continue
                            if not size:
                                self.played.clear()
                                began = time.monotonic()
                                await self.send("audio-start", sound)
                            if not started:
                                started = True
                                if ended:
                                    print(f"{self.name} reply started after {time.perf_counter() - ended:.1f} s", flush=True)
                            if not waiting:
                                limit.reschedule(None)  # the reply itself has begun
                            size += len(audio)
                            await self.send("audio-chunk", sound, audio)
                        ready.popleft()
                    if size:
                        lasts = size / 2 / sound["rate"]
                        await self.send("audio-stop")
                        try:
                            await asyncio.wait_for(self.played.wait(), lasts + 5)
                            if time.monotonic() - began < lasts - 0.1:  # cut off: a new request is about to arrive
                                await asyncio.sleep(CUT_S)
                        except TimeoutError:
                            played = False
                            log.warning("the Echo didn't say it had finished playing")
                        coming = False
                        if waiting and not ready and not stop.is_set():  # after the answer itself, only the end is missing
                            with contextlib.suppress(asyncio.TimeoutError):
                                await asyncio.wait_for(more(), MORE_S)
                            if not ready and not stop.is_set():  # keep the ring lit until the rest is there
                                coming = True
                                await self.send("reply-coming")
            if not started and not stop.is_set():  # nothing to say: don't leave the Echo waiting
                await self.send("error", {"text": "No reply", "code": "no-reply"})
            return started and played
        except TimeoutError:
            if stop.is_set():
                return False
            stop.set()
            log.warning("no reply within %d s", REPLY_S)
            await self.send("error", {"text": "No reply in time", "code": "timeout"})
        except OSError:
            stop.set()  # the Echo went away
