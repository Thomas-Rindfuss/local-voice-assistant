"""Tells whose voice it is, by comparing it with the voices it has learned. Optional: without a voice profile nothing changes.

Someone says "set up my voice profile" to an Echo, gives a name and repeats 14 sentences, half at each of two Echos if there are two.
Recordings of those sentences stay in agent/data/voices on this PC. Deleting a person's folder there makes it forget that voice.

It is made for telling a household apart, not for security: a recording or a similar voice could fool it.
"""

import logging
import re
import shutil
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path

import kaldi_native_fbank as fbank
import numpy as np
import onnxruntime
import soundfile

import home_settings
from history import key_of
from speech import RATE, WINDOW, SpeechDetector

MODEL = Path(__file__).resolve().parent / "models" / "voxceleb_resnet34_LM.onnx"
SURE = home_settings.VOICES["match"]  # this alike, it is that person. Usually 0.4. Measured: the same person 0.53 to 0.78 from a second of speech, others 0.21 at most
LEAD = 0.1  # and this much more alike than the next person
OTHER, OTHER_S = home_settings.VOICES["mismatch"], 1.0  # less alike than this, in at least this many seconds of speech: someone else has taken over
ANSWER_S, SENTENCE_S, MOVE_S = 60, 180, 15 * 60  # how long a lesson waits for a name, a sentence, or the walk to the other Echo
ENOUGH = 9  # sentences needed for a profile
HALVES = (
    ("What's the weather going to be like this weekend?", "Lights off.", "Remind me to call the dentist tomorrow morning at nine.",
     "What time is it?", "Tell me something interesting about the ocean.", "Turn on the fan.", "What's on my calendar for next week?"),
    ("Is there a good Italian restaurant near here that's open tonight?", "Stop the timer.", "Set the kitchen lights to fifty percent.",
     "Good morning.", "How long would it take to fly from here to Japan?", "Turn it up.", "Did anyone send me an email about the school trip?"),
)
SET_UP = re.compile(
    r"(?:please |jarvis |lets |i want to |i would like to |id like to |can you |could you |can we |help me )*"
    r"(?:(?:set ?up|setup|create|make|add|start|record|redo) (?:me )?(?:(?:a|an|my|another|the) )?(?:new )?voice ?(?:profile|print)|(?:learn|recognize) my voice)"
    r"(?: for me)?(?: again)?(?: please)?")
NAME = re.compile(r"[^\W\d_](?:[^\W\d_]|['’-])*(?: [^\W\d_](?:[^\W\d_]|['’-])*){0,2}")
CANCEL = {"stop", "cancel", "never mind", "nevermind", "quit", "forget it", "be quiet"}
YES, NO = {"yes", "yeah", "yep", "yup", "correct", "right", "sure", "ok", "okay"}, {"no", "nope", "nah", "wrong"}

log = logging.getLogger("voice.who")


def plain(text):
    return " ".join(re.sub(r"[^\w\s]", "", text).lower().split())


class Voices:
    def __init__(self, folder: Path, protected=lambda name: False):
        """protected: whether a name can only be recorded again by the same voice, because it opens someone's email."""
        self.protected = protected
        self.folder, self.lock, self.lesson = folder, threading.Lock(), None
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])
        self.options = fbank.FbankOptions()
        self.options.frame_opts.dither = 0
        self.options.frame_opts.window_type = "hamming"
        self.options.mel_opts.num_bins = 80
        self.detector, self.detecting = SpeechDetector(), threading.Lock()
        self.load()

    def load(self):
        """Learned voices: name -> the average of that person's sentences."""
        known = {}
        for person in sorted(p for p in self.folder.glob("*/") if not p.name.startswith(".")):
            prints = [self.print_of(soundfile.read(f, dtype="float32")[0])[0] for f in sorted(person.glob("*.wav"))]
            if prints := [p for p in prints if p is not None]:
                average = np.mean(prints, axis=0)
                known[person.name] = average / np.linalg.norm(average)
        self.known = known

    def print_of(self, audio):
        """(the voiceprint, seconds of speech in it). The voiceprint is None if there is too little speech."""
        windows = [audio[i:i + WINDOW] for i in range(0, len(audio) - WINDOW + 1, WINDOW)]
        with self.detecting:
            self.detector.reset()
            speech = [w for w in windows if self.detector(w) > 0.5]
        seconds = len(speech) * WINDOW / RATE
        if seconds < 0.3:
            return None, seconds
        sound = fbank.OnlineFbank(self.options)
        sound.accept_waveform(RATE, (np.concatenate(speech) * 32768).tolist())
        sound.input_finished()
        frames = np.stack([sound.get_frame(i) for i in range(sound.num_frames_ready)])
        found = self.model.run(None, {"feats": (frames - frames.mean(0))[None].astype(np.float32)})[0][0]
        return found / np.linalg.norm(found), seconds

    def identify(self, audio, current=None):
        """(name, or None if it isn't sure, a line for the log, and whether this sentence alone was enough). `current` spoke to this Echo just before, so a short or
        unclear sentence is taken to be from them, unless it clearly isn't."""
        found, seconds = self.print_of(audio)
        alike = {} if found is None else {name: float(found @ known) for name, known in self.known.items()}
        name, sure, ranked = None, False, sorted(alike.items(), key=lambda a: -a[1])
        if ranked and ranked[0][1] >= SURE and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= LEAD):
            name, sure = ranked[0][0], True
        elif current in self.known and not (seconds >= OTHER_S and (alike.get(current, 0) < OTHER or ranked[0][1] > alike[current])):
            name = current
        return name, f"{seconds:.1f} s of speech, " + (", ".join(f"{n} {v:.2f}" for n, v in ranked) or "too short") + f" -> {name or 'not sure'}", sure

    # ---- learning a voice ----

    def begin(self, place):
        """Start a lesson at this Echo. The next thing said there is the person's name."""
        with self.lock:
            self._drop()
            self.lesson = {"place": place, "stage": "name", "at": time.monotonic()}

    def learn(self, place, audio, text, echos=1):
        """If this belongs to a lesson: (what to say, whether to go on listening). Otherwise None. echos: how many are connected."""
        said = plain(text)
        if SET_UP.fullmatch(said):
            self.begin(place)
            return "Sure. What's your first name?", True
        with self.lock:
            lesson = self.lesson
            if not lesson:
                return None
            wait = {"name": ANSWER_S, "confirm": ANSWER_S, "say": SENTENCE_S, "move": MOVE_S}[lesson["stage"]]
            if time.monotonic() - lesson["at"] > wait:
                self._drop()
                return None
            if lesson["stage"] == "move":
                if place == lesson["place"] or "ready" not in said.split():
                    return None  # the Echos work as usual meanwhile
                lesson.update(place=place, stage="say")
                return self._next("Second half.")
            if place != lesson["place"]:
                return None
            lesson["at"] = time.monotonic()
            if said in CANCEL:
                self._drop()
                return "OK, I've stopped. Nothing was saved.", False
            return getattr(self, "_" + lesson["stage"])(audio, text, said, echos)

    def _drop(self):
        self.lesson = None
        shutil.rmtree(self.folder / ".new", ignore_errors=True)

    def _name(self, audio, text, said, echos):
        name = re.sub(r"[^\w\s'’-]", "", text).strip()
        name = re.sub(r"^(?:(?:hi|hello|um|uh|well|sure|ok|okay|yes|its|it's|it is|im|i'm|i am|this is|call me|(?:my |the )?(?:first )?name(?:'s| is|s)?) )+", "", name, flags=re.I)
        if not NAME.fullmatch(name) or len(name) > 30:
            return "Sorry, I didn't get that. Please say just your first name.", True
        name = " ".join(w[0].upper() + w[1:] for w in name.split())
        name = next((k for k in self.known if key_of(k) == key_of(name)), name)  # "Ann Marie" is Ann-Marie: they share their files
        if name not in self.known and self.protected(name):  # the account of someone whose voice was removed
            self._drop()
            return f"There is still a Google account for {name} on the PC. It has to be removed there first, so nothing was saved.", False
        self.lesson.update(stage="confirm", name=name)
        return f"I already know {name}'s voice. Shall I record it again?" if name in self.known else f"{name}. Is that right?", True

    def _confirm(self, audio, text, said, echos):
        words = set(said.split())
        if words & NO:
            self.lesson["stage"] = "name"
            return "OK. What's your first name?", True
        if not words & YES:
            return f"Is your name {self.lesson['name']}? Please say yes or no.", True
        shutil.rmtree(self.folder / ".new", ignore_errors=True)
        (self.folder / ".new").mkdir(parents=True)
        self.lesson.update(stage="say", half=0, next=0, tries=0, saved=0)
        return self._next(f"Hi {self.lesson['name']}. I'll say a sentence, and you repeat it in your normal voice. I won't do what it says.")

    def _say(self, audio, text, said, echos):
        lesson = self.lesson
        if SequenceMatcher(None, said, plain(HALVES[lesson["half"]][lesson["next"]])).ratio() < 0.5:
            lesson["tries"] += 1
            if lesson["tries"] < 3:
                return self._next("Let's try that one again.")
        else:
            soundfile.write(self.folder / ".new" / f"{lesson['half'] + 1}-{lesson['next'] + 1}.wav", audio, RATE, subtype="PCM_16")
            lesson["saved"] += 1
        lesson.update(next=lesson["next"] + 1, tries=0)
        if lesson["next"] < len(HALVES[0]):
            return self._next()
        if lesson["half"] + 1 < len(HALVES):
            lesson.update(half=lesson["half"] + 1, next=0)
            if echos > 1:
                lesson["stage"] = "move"
                return "That's half. Now go to another Echo and say: hey Jarvis, I'm ready.", False
            return self._next("That's half. Now stand somewhere else in the room.")
        name, saved = lesson["name"], lesson["saved"]
        if saved < ENOUGH:
            self._drop()
            return "Sorry, I couldn't hear enough of those clearly, so nothing was saved. Please try again somewhere quieter.", False
        if self.protected(name) and not (name in self.known and self._same(name)):
            self._drop()
            return f"That doesn't sound like {name}, so I kept the voice I already had.", False
        old = self.folder / name
        if old.exists():  # they agreed to record it again
            shutil.rmtree(old)
        (self.folder / ".new").rename(old)
        self.lesson = None
        self.load()
        return f"That's everything. Thank you, {name}. I'll know your voice from now on.", False

    def _same(self, name):
        """Whether the new recordings are the voice that is already known by this name, and nobody else's."""
        prints = [self.print_of(soundfile.read(f, dtype="float32")[0])[0] for f in (self.folder / ".new").glob("*.wav")]
        if not (prints := [p for p in prints if p is not None]):
            return False
        new = np.mean(prints, axis=0)
        new /= np.linalg.norm(new)
        alike = {k: float(new @ known) for k, known in self.known.items()}
        return alike[name] >= SURE and all(alike[name] - v >= LEAD for k, v in alike.items() if k != name)

    def _next(self, first=""):
        self.lesson["at"] = time.monotonic()
        return f"{first} Say after me: {HALVES[self.lesson['half']][self.lesson['next']]}".strip(), True
