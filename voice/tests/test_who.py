"""Test voice profiles and the saved history without sound or a model: python tests/test_who.py"""

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent / "agent")]

import numpy as np

import who
from history import History

right = failed = 0


def check(name, ok, detail=""):
    global right, failed
    right, failed = right + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL", name, detail)


def voice(*parts):
    v = np.array(parts, float)
    return v / np.linalg.norm(v)


v = who.Voices(Path(tempfile.mkdtemp()) / "voices")
check("no folder: nobody known", v.known == {})
sound = np.zeros(16000, np.float32)

# ---- whose voice ----
v.known = {"Ann": voice(1, 0, 0), "Bob": voice(0, 1, 0)}
for heard, seconds, current, expected in [
    (voice(1, .2, .5), 2, None, "Ann"), (voice(.3, .1, 1), 2, None, None), (None, .1, None, None), (None, .1, "Ann", "Ann"),
    (voice(.3, .1, 1), 2, "Ann", "Ann"), (voice(.1, .1, 1), 2, "Ann", None), (voice(.1, .1, 1), .5, "Ann", "Ann"),
    (voice(0, 1, .5), 2, "Ann", "Bob"), (voice(1, 1, 0), 2, None, None), (voice(1, 1, 0), 2, "Bob", "Bob"), (voice(.1, .1, 1), 2, "Gone", None)]:
    v.print_of = lambda audio: (heard, seconds)
    got = v.identify(sound, current)[0]
    check(f"voice {heard} {seconds}s after {current}", got == expected, got)

# ---- the words that start it ----
for text in ("Set up my voice profile.", "Jarvis, set up a voice profile", "Can you create a voice profile for me?", "Learn my voice.",
             "I'd like to set up a new voice profile, please.", "Let's set up my voice profile", "Setup my voice profile"):
    check(text, who.SET_UP.fullmatch(who.plain(text)))
for text in ("What is a voice profile?", "Turn up my voice", "Set up my profile on the TV", "Delete my voice profile", "Don't set up a voice profile"):
    check(text, not who.SET_UP.fullmatch(who.plain(text)))


def lesson(echos, script, known=()):
    """Go through a lesson. script: (place, words) pairs. Returns the replies."""
    v.known = {k: voice(1, 0, 0) for k in known}
    v.print_of = lambda audio: (voice(1, 0, 0), 2.0)
    v.lesson = None
    return [v.learn(place, sound, text, echos) for place, text in script]


def half(n, place):
    return [(place, s) for s in who.HALVES[n]]


start = [("A", "Set up my voice profile."), ("A", "My name is anna."), ("A", "Yes, that's right.")]
r = lesson(1, start + half(0, "A") + half(1, "A"))
check("one Echo: finished there", "everything" in r[-1][0] and not r[-1][1] and set(v.known) == {"Anna"}, r[-1])
check("asks for the name, then makes sure", "name" in r[0][0] and r[1] == ("Anna. Is that right?", True), r[:2])
check("all recordings are kept", len(list((v.folder / "Anna").glob("*.wav"))) == 14 and not (v.folder / ".new").exists())

r = lesson(2, start[:1] + [("A", "It's Bob"), ("A", "Yes")] + half(0, "A") + [("A", "What time is it?"), ("B", "Turn on the fan."), ("B", "I'm ready.")]
           + half(1, "B"))
check("two Echos: sends them to the other", "another Echo" in r[9][0] and not r[9][1], r[9])
check("meanwhile requests work as usual", r[10] is None and r[11] is None, r[10:12])
check("then the second half", "Second half" in r[12][0] and "everything" in r[-1][0] and (v.folder / "Bob").exists(), r[-1])

r = lesson(1, start + [("A", "Lights off"), ("B", "Turn on the light")])
check("the wrong sentence: asks again", "try that one again" in r[3][0] and "weather" in r[3][0], r[3])
check("another Echo is left alone", r[4] is None)
r = lesson(1, start + [("A", "Stop."), ("A", "What time is it?")])
check("stop: nothing saved", "stopped" in r[3][0] and r[4] is None and not (v.folder / ".new").exists())
r = lesson(1, start + [("A", "hm")] * 42)
check("nothing clear: nothing saved", "Sorry" in r[-1][0] and v.lesson is None, r[-1])

files = sorted((v.folder / "Anna").glob("*.wav"))
r = lesson(1, start[:2] + [("A", "No.")], known=["Anna"])
check("a known name: asks before replacing", "already know" in r[1][0] and "name" in r[2][0], r[1:])
r = lesson(1, start + [("A", "Cancel")], known=["Anna"])
check("the old voice stays until the new one is complete", sorted((v.folder / "Anna").glob("*.wav")) == files)
r = lesson(1, start[:2] + [("A", "No, it's wrong"), ("A", "I'm Hannah"), ("A", "yeah")])
check("a wrong name can be corrected", "Hi Hannah" in r[-1][0], r)
for text, name in [("Maria.", "Maria"), ("Hi, I'm Mary Ann.", "Mary Ann"), ("This is José", "José"), ("My first name is O'Neil", "O'Neil")]:
    r = lesson(1, [start[0], ("A", text)])
    check(f"name in {text!r}", r[1][0].startswith(name + "."), r[1])
r = lesson(1, [start[0], ("A", "../../x")])
check("a name can't be a path", v.lesson["name"] == "X", r[1])
for text in ("12", "I don't want to tell you my name now"):
    r = lesson(1, [start[0], ("A", text)])
    check(f"not a name: {text!r}", "didn't get that" in r[1][0], r[1])
lesson(1, start)
v.lesson["at"] -= who.SENTENCE_S + 1
check("an old lesson is dropped", v.learn("A", sound, "Turn on the light", 1) is None and v.lesson is None)

import home_settings
v.protected = lambda name: name == "Anna"
v.known, v.lesson = {"Anna": voice(0, 1, 0)}, None  # another voice than the one that is speaking
r = [v.learn(place, sound, text, 1) for place, text in start + half(0, "A") + half(1, "A")]
check("nobody else can take over the voice that opens the email", "doesn't sound like Anna" in r[-1][0]
      and sorted((v.folder / "Anna").glob("*.wav")) == files and not (v.folder / ".new").exists(), r[-1])
r = lesson(1, start + half(0, "A") + half(1, "A"), known=["Anna"])
check("they can record it again themselves", "everything" in r[-1][0], r[-1])
v.protected = lambda name: False

ann, bob = voice(1, 0, 0), voice(0, 1, 0)
v.known = {"Ann": ann, "Bob": bob}
v.print_of = lambda audio: (voice(0.26, 0.39, 0.88), 6.0)
check("a long sentence that is more like Bob isn't Ann's, though she just spoke", v.identify(sound, "Ann")[0] is None, v.identify(sound, "Ann"))
v.print_of = lambda audio: (voice(0.39, 0.26, 0.88), 6.0)
check("an unclear one that is most like her is", v.identify(sound, "Ann")[0] == "Ann")


def record(name, sounds_like, known, protected):
    v.known, v.lesson = dict(known), None
    v.print_of = lambda audio: (sounds_like, 2.0)
    v.protected = lambda n: who.key_of(n) in protected
    said = [v.learn("A", sound, t, 1) for _, t in [start[0], ("A", name), start[2]] + half(0, "A") + half(1, "A")]
    done = [s for s in said if s and not s[1]]
    return done[0][0] if done else str(said[-1])


said = record("Ann Marie", bob, {"Ann-Marie": ann}, {"ann-marie"})
check("a name that shares its files is the same person", "doesn't sound like Ann-Marie" in said, said)
said = record("Ann", bob, {}, {"ann"})
check("a removed person's account can't be claimed", "still a Google account" in said and not (v.folder / "Ann").exists(), said)
said = record("Ann", voice(0.45, 0.88, 0), {"Ann": ann, "Bob": bob}, {"ann"})
check("nor by someone who is known as somebody else", "doesn't sound like Ann" in said, said)
v.protected = lambda name: False

# ---- settings ----
for given, name, expected in [({}, "match", 0.4), ({"voices": {"match": 0.55}}, "match", 0.55), ({"voices": {"match": 5}}, "match", 0.4),
                              ({"voices": {"match": "high"}}, "match", 0.4), ({"voices": [1]}, "mismatch", 0.25),
                              ({"voices": {"match": 0.3, "mismatch": 0.5}}, "mismatch", 0.3), ({"voices": {"typo": 1}}, "match", 0.4)]:
    got = home_settings._voices(given)[name]
    check(f"settings {given}", got == expected, got)

# ---- history ----
h = History(Path(tempfile.mkdtemp()) / "history" / "anna.jsonl")
check("empty history", "Nothing" in h.search("fan", 30))
h.add("Which fan did you say is quieter?", "The one in the office.")
old = {"at": (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds"), "said": "Let's plan the Japan trip in April.", "reply": "Sounds fun. Shall I note it?"}
h.file.write_text(json.dumps(old) + "\nbroken line\n" + h.file.read_text(encoding="utf-8"), encoding="utf-8")
check("finds last week's trip", "April" in h.search("trips Japan", 30) and "office" not in h.search("trips Japan", 30), h.search("trips Japan", 30))
check("only as far back as asked", "Nothing" in h.search("Japan", 3))
check("no words: the latest", "April" in h.search("", 30) and "office" in h.search("what did we talk about last week", 30))

print(f"{right} right, {failed} failed")
sys.exit(bool(failed))
