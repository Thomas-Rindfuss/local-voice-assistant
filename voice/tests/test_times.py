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
    "It costs $11.09.": "It costs eleven dollars and nine cents.",
    "Pay $45.98, $40.00 or $1.": "Pay forty-five dollars and ninety-eight cents, forty dollars or one dollar.",
    "From $0.99 to $9.01/month.": "From ninety-nine cents to nine dollars and one cent/month.",
    "$179 now.": "one hundred seventy-nine dollars now.",
    "It raised $1.5 million.": "It raised 1.5 million dollars.",
    "The ratio is 3:1.": "The ratio is 3:1.",
    "It closes at 10 PM.": "It closes at ten PM.",
    "I am 5 minutes away.": "I am 5 minutes away.",
    "It is 5.1.4.": "It is 5 point 1 point 4.",
    "On 30.12.2026.": "On 30.12.2026.",
    "Version v4.10.3, then 3.15.": "Version 4 point 10 point 3, then 3.15.",
    "It weighs 5.1 pounds.": "It weighs 5.1 pounds.",
    "It is due on 01/01/2027.": "It is due on January first, twenty twenty-seven.",
    "Due 13/01/2027.": "Due January thirteenth, twenty twenty-seven.",
    "Expected on Monday, December 28, and Dec 30, 2026.": "Expected on Monday, December twenty-eighth, and December thirtieth, twenty twenty-six.",
    "January 2, 3 or 12, or February 20 at 9 AM.": "January second, 3 or 12, or February twentieth at nine AM.",
    "May 5th, 1999 and June 21, 2007.": "May fifth, nineteen ninety-nine and June twenty-first, two thousand seven.",
    "In January 2027 it may 5 times.": "In January 2027 it may 5 times.",
    "On 02/30/2027 and 1/2 cup.": "On 02/30/2027 and 1/2 cup.",
    "Since 3/4/2019.": "Since March fourth, twenty nineteen.",
    "It comes 2027-01-14.": "It comes January fourteenth, twenty twenty-seven.",
    "It costs $1,373.01.": "It costs one thousand three hundred seventy-three dollars and one cent.",
    "It costs $12,000, or $2500.50.": "It costs twelve thousand dollars, or two thousand five hundred dollars and fifty cents.",
    "About 1,739 emails.": "About one thousand seven hundred thirty-nine emails.",
    "Number 940010000000.": "Number nine four zero zero, one zero zero zero, zero zero zero zero.",
    "Order W1468667025.": "Order W one four six, eight six six seven, zero two five.",
    "Order 43450 in 2027.": "Order 43450 in 2027.",
    "The card ending in 6027.": "The card ending in six zero two seven.",
    "Call 207-555-0134.": "Call 207-555-0134.",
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
