"""Check that times are written out for the voice, on both clocks, and other numbers left alone.

    python tests/test_times.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import speech
from speech import speakable

EXPECTED = {
    "It's 11:09 PM.": "It's eleven oh nine PM.",
    "It's 12:01 AM.": "It's twelve oh one AM.",
    "It's 3:00 PM.": "It's three PM.",
    "Lunch is at 12:00.": "Lunch is at twelve o'clock.",
    "It's 7:15 p.m. now.": "It's seven fifteen p.m. now.",
    "It's 10:30 AM.": "It's ten thirty AM.",
    "It's 3:42pm.": "It's three forty-two pm.",
    "Open 09:05 AM-5:20 PM.": "Open nine oh five AM-five twenty PM.",
    "**8:10 PM**, then 9:59 PM": "eight ten PM, then nine fifty-nine PM",
    "The record is 1:05:30.": "The record is 1:05:30.",
    "At 15:05 it lands.": "At three oh five PM it lands.",
    "At 0:30 and 22:00.": "At twelve thirty AM and ten PM.",
    "It costs $11.09.": "It costs $11.09.",
    "The ratio is 3:1.": "The ratio is 3:1.",
    "It closes at 10 PM.": "It closes at ten PM.",
    "I am 5 minutes away.": "I am 5 minutes away.",
    "It is 5.1.4.": "It is 5 point 1 point 4.",
    "On 30.12.2026.": "On 30.12.2026.",
    "Version v4.10.3, then 3.15.": "Version 4 point 10 point 3, then 3.15.",
    "It weighs 5.1 pounds.": "It weighs 5.1 pounds.",
}
EXPECTED_24 = {
    "It's 3:05 PM.": "It's fifteen oh five.",
    "It's 15:05.": "It's fifteen oh five.",
    "It's 11:09 AM.": "It's eleven oh nine.",
    "It's 12:01 AM.": "It's zero oh one.",
    "It's 12:30 PM.": "It's twelve thirty.",
    "It's 23:42.": "It's twenty-three forty-two.",
    "It's 22:00.": "It's twenty-two hundred.",
    "It closes at 10 PM.": "It closes at twenty-two hundred.",
    "The record is 1:05:30.": "The record is 1:05:30.",
}
bad = [(text, speakable(text)) for text, wanted in EXPECTED.items() if speakable(text) != wanted]
speech.CLOCK_24 = True
bad += [(text, speakable(text)) for text, wanted in EXPECTED_24.items() if speakable(text) != wanted]
EXPECTED |= {f"{text} (24)": wanted for text, wanted in EXPECTED_24.items()}
for text, got in bad:
    print("FAIL ", text, "->", got)
print(f"{len(EXPECTED) - len(bad)} right, {len(bad)} failed")
sys.exit(bool(bad))
