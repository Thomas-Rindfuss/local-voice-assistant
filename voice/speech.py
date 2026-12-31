"""Local speech models. Everything here runs on the processor, not the GPU."""

import os
import re
import threading
from pathlib import Path

MODELS = Path(__file__).resolve().parent / "models"
os.environ.setdefault("HF_HOME", str(MODELS / "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # models are already downloaded

import numpy as np
import onnxruntime as ort
import silero_vad
import transcribe_cpp
from pocket_tts import TTSModel
from transformers import WhisperFeatureExtractor

import voices

RATE = 16000  # microphone sample rate
WINDOW = 512  # samples per speech-detector step (32 ms)
MS = 32  # the same step in milliseconds

# How long a silence ends your turn: (you sounded finished, you sounded unfinished)
PAUSES = {"quick": (400, 1000), "normal": (640, 1500), "patient": (1000, 2400)}
CHECK_MS = 320  # silence before asking the turn detector
MAX_SPEECH_MS = 30_000


def _onnx(path, threads=1):
    options = ort.SessionOptions()
    options.inter_op_num_threads = 1
    options.intra_op_num_threads = threads
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


class SpeechDetector:
    """Silero: how likely is it that this 32 ms window contains speech?"""

    def __init__(self):
        self._net = _onnx(Path(silero_vad.__file__).parent / "data" / "silero_vad.onnx")
        self.reset()

    def reset(self):
        self._state = np.zeros((2, 1, 128), np.float32)
        self._context = np.zeros(64, np.float32)

    def __call__(self, window):
        x = np.concatenate([self._context, window])[None]
        out, self._state = self._net.run(
            None, {"input": x, "state": self._state, "sr": np.array(RATE, np.int64)}
        )
        self._context = window[-64:]
        return float(out[0][0])


class TurnDetector:
    """Smart Turn: does the speaker sound finished?"""

    def __init__(self):
        self._net = _onnx(MODELS / "smart-turn-v3.2-cpu.onnx", threads=2)
        self._features = WhisperFeatureExtractor(chunk_length=8)

    def __call__(self, audio):
        size = 8 * RATE
        audio = audio[-size:]
        audio = np.pad(audio, (size - len(audio), 0))  # silence first, speech last
        features = self._features(
            audio, sampling_rate=RATE, return_tensors="np", padding="max_length",
            max_length=size, truncation=True, do_normalize=True,
        ).input_features
        return float(self._net.run(None, {"input_features": features.astype(np.float32)})[0][0].item())


class Transcriber:
    """Parakeet: speech to text. Use from one thread at a time."""

    def __init__(self):
        self._model = transcribe_cpp.Model(
            str(MODELS / "parakeet-unified-en-0.6b-Q8_0.gguf"), backend="cpu"
        )
        self._session = self._model.session()
        self._names = []

    def favour(self, names):
        """Words to prefer when it hears something close to them: the names of the home's devices."""
        self._names = list(names) if self._model.supports("vocabulary") else []

    def __call__(self, audio):
        return self._session.run(audio, vocabulary=self._names or None).text.strip()


class Voice:
    """Pocket TTS: text to speech, streamed. Use from one thread at a time."""

    def __init__(self, name=voices.USUAL):
        self._model = TTSModel.load_model(language="english")
        try:
            self.use(name if name in voices.VOICES and voices.here(name) else voices.USUAL)
        except Exception as e:
            print(f"The voice {name} couldn't be used, so the usual one is: {e!r}", flush=True)
            self.use(voices.USUAL)
        self.rate = self._model.sample_rate

    def use(self, name):
        """Speak with this voice from the next sentence on. It has to be downloaded already."""
        state = self._model.get_state_for_audio_prompt(name if name == voices.USUAL else voices.file_of(name))
        self._voice, self.name, self._gain = state, name, voices.VOICES[name].gain

    def stream(self, text, stop: threading.Event):
        """Yield 16-bit audio chunks until finished or stopped."""
        for chunk in self._model.generate_audio_stream(self._voice, text, stop=stop):
            if stop.is_set():
                return
            yield (np.clip(chunk.numpy() * self._gain, -1, 1) * 32767).astype("<i2").tobytes()


# "live" as in "not offline" rhymes with "five", but the voice says it as in "I live here".
# "lyve" makes it say the right one. Only where the words around it show that meaning.
_LIVE = re.compile(
    r"""(?P<before>\b(?:is|are|was|were|be|been|being|go|goes|going|gone|went|stay|stays|as|or|not|now|already|currently
          |fully|back|again|a|the|its|our|your|their|any|broadcast|aired|airing|performed|recorded|stream|streams
          |streamed|streaming|(?:track|follow|watch|see|check|show|stream)(?:s|ing|ed)?\s+(?:it|them|that|this))\s+|['’](?:s|m|re)\s+)live\b
      |\blive(?=[ -](?:music|stream|show|data|update|feed|video|audio|event|broadcast|coverage|score|traffic|weather
          |radar|wire|concert|performance|chat|camera|view|tv|television|sport|version|demo|album|recording|session
          |audience|game|status|tracking|location|information|info|result|system|server|connection|link|site|website|action|news|report)
          (?:s|es|ing|ed)?\b)
      |\blive(?=\s+(?:on\s+(?:air|tv|television|stage|youtube|twitch)|from)\b)""",
    re.IGNORECASE | re.VERBOSE,
)
# "We now live in Denver" is the verb, though "now live" alone would match above.
_LIVING = re.compile(r"\b(?:I|you|we|they|who|people)\s+(?:now|currently|already|not)\s+live$", re.IGNORECASE)


def _say_live(text):
    def respell(match):
        if _LIVING.search(text[: match.end()]):
            return match.group()
        word = match.group()[-4:]
        return match.group()[:-4] + ("LYVE" if word.isupper() else word[0] + "yve")

    return _LIVE.sub(respell, text)


# Given "11:09", the voice often says "eleven though nine". Written out, it gets it right.
_TIME = re.compile(r"(?<![\d:.,/])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(?:\s*(?P<half>[ap]\.?m)\b)?", re.IGNORECASE)
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty"}


CLOCK_24 = False  # "fifteen oh five" instead of "three oh five PM". The server sets it from settings.json
_WHOLE_HOUR = re.compile(r"(?<![\d:.,/$-])(0?[1-9]|1[0-2])\s*(?P<half>[ap]\.?m)\b", re.IGNORECASE)


def _number(n):
    return _ONES[n] if n < 20 else _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")


def _say_time(text):
    def words(match):
        hour, minute = int(match[1]), int(match[2]) if match.re is _TIME else 0
        half = match["half"] or ""
        if CLOCK_24:
            if half and hour <= 12:
                hour = hour % 12 + (12 if half[0] in "pP" else 0)
            return f"{_number(hour)} " + ("hundred" if not minute else f"oh {_number(minute)}" if minute < 10 else _number(minute))
        if not half and not 1 <= hour <= 12:  # 15:05
            half = "PM" if hour else "AM"
        said = _number((hour - 1) % 12 + 1)
        if minute:
            said += f" oh {_number(minute)}" if minute < 10 else f" {_number(minute)}"
        elif not half:
            said += " o'clock"
        return f"{said} {half}" if half else said

    return _WHOLE_HOUR.sub(words, _TIME.sub(words, text))


# "5.1.4" sounds like "5.14". An ordinary 5.1 is fine, and 30.12.2026 is a date.
_VERSION = re.compile(r"(?<![\w.,$])(?!\d{1,2}\.\d{1,2}\.(?:19|20)\d\d\b)[vV]?(\d+(?:\.\d+){2,})(?![\w]|\.\d)")


def speakable(text):
    """Turn written text into something that reads aloud well."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # links: keep the label
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"\s*°\s*F\b", " degrees", text)
    text = text.replace("°", " degrees").replace("%", " percent")
    text = _VERSION.sub(lambda match: match[1].replace(".", " point "), text)
    text = _say_time(text)
    text = _say_live(re.sub(r"\s+", " ", text).strip())
    return text if re.search(r"\w", text) else ""


class SentenceSplitter:
    """Collect streamed text and hand back whole sentences as soon as they are complete."""

    _END = re.compile(r"[.!?…][\"')\]]*\s+|\n+")

    def __init__(self):
        self._text = ""

    def add(self, text):
        self._text += text
        sentences = []
        while match := self._END.search(self._text):
            sentences.append(self._text[: match.end()].strip())
            self._text = self._text[match.end():]
        return [s for s in sentences if s]

    def flush(self):
        rest, self._text = self._text.strip(), ""
        return [rest] if rest else []


def in_sentences(text):
    """Only a long text, so that its first words don't have to wait for the rest."""
    splitter = SentenceSplitter()
    return splitter.add(text) + splitter.flush() if len(text) > 200 else [text]


# Said while a slow tool works, so that there is no long silence. Short: it has to be over before the answer is ready.
WAITING = {
    "check_email": "Let me go through your emails.",
    "read_email": "Let me open that email.",
    "track_package": "Let me look for the shipping email.",
    "web_search": "Let me look that up.",
    "find_places": "Let me look that up.",
    "research": "Let me look into that.",
    "look_up_for_task": "Let me look into that.",
    "setup_help": "Let me check that.",
}


class Waiting(str):
    """A line that only fills the time, and isn't the reply yet."""


PAUSE_S = 0.6  # at least this much silence after such a line, because the reply is a new thought


def pause_after(audio: bytes, rate: int) -> bytes:
    """The silence that is missing at the end of a waiting line. If the reply takes longer, it holds nothing up."""
    level = np.abs(np.frombuffer(audio, "<i2").astype(np.int32))
    if not level.size or not level.max():
        return b""
    quiet = level.size - 1 - np.flatnonzero(level > level.max() * 0.05)[-1]
    return bytes(2 * max(0, int(PAUSE_S * rate) - int(quiet)))


class Announcements:
    """Leave out "I'll check that for you."-style lines the model says just before using a tool.

    For a slow tool there is a short line of our own instead, once in a reply. It is spoken while the tool works, so it
    doesn't hold up the answer. The model's own line comes too irregularly for that, and may guess what the tool will find.

    Only a reply's first sentence, and only one that sounds like an announcement, is held back: dropped if a tool
    starts next, spoken as soon as anything else follows. Every other sentence passes through at once.
    """

    _SOUNDS_LIKE = re.compile(
        r"^(i'll|i will|let me|i'm going to|i am going to|i'm checking|checking|looking|pulling|getting|"
        r"turning|switching|setting|starting|opening|closing|adjusting|"
        r"one moment|just a (moment|second)|give me a (moment|second))\b", re.I)

    def __init__(self, will_look=lambda name, before: True):
        """will_look: whether that tool will really look something up, given the names of those used before it."""
        self._held, self._first, self._spoke = [], True, False
        self._will_look, self._used = will_look, set()

    def add(self, sentence):
        if self._first:
            self._first = False
            if self._SOUNDS_LIKE.match(sentence.strip()):
                self._held = [sentence]
                return []
            self._spoke = True
            return [sentence]
        out, self._held, self._spoke = self._held + [sentence], [], True
        return out

    def tool_started(self, name=""):
        """What to say while this tool works, if anything."""
        self._held, self._first = [], True  # the text after the tool may announce the next one
        before = set(self._used)
        self._used.add(name)
        if self._spoke or name not in WAITING or not self._will_look(name, before):
            return []
        self._spoke = True
        return [Waiting(WAITING[name])]

    def flush(self):
        out, self._held = self._held, []
        return out
