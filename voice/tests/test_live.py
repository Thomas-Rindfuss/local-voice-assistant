"""'live' as in 'not offline' is respelled for the voice; 'I live here' is left alone. And what is said while a tool works.

    python tests/test_live.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from speech import WAITING, Announcements, pause_after, speakable

FIVE = ["The server is live.", "The update is now live.", "It's live!", "We're live.", "The site went live today.",
        "Your page will go live at noon.", "It will be live soon.", "Both servers are live.", "I have live weather data.",
        "There's live music tonight.", "Here is a live update.", "The game is broadcast live on TV.", "The change is **live** now.",
        "They are live.", "Live from Denver, it's the news.", "We are now live.", "You can watch the live stream.",
        "The system is currently live.", "Is it live or offline? It's not live.", "I'm going live.",
        "I can't track it live, but the carrier can.", "There is no live tracking.", "You can watch it live."]
GIVE = ["I live here.", "Where do you live?", "People who live in Denver", "We now live in Denver.", "They all live nearby.",
        "Bears live in the forest.", "You can live on Main Street.", "Cats live about 15 years.", "I want to live there.",
        "She used to live in Tampa.", "They live there.", "You both live in Florida.", "The people that live next door",
        "How long do dogs live?", "See where they live.", "Check that they live there.", "He lives there and she lived here."]
bad = [t for t in FIVE if "yve" not in speakable(t)] + [t for t in GIVE if "yve" in speakable(t)]
for t in bad:
    print("FAIL ", t, "->", speakable(t))


def spoken(*events, look=lambda name, before: True):
    """What is said aloud, for what the model says and the (tools) it uses."""
    a, out = Announcements(look), []
    for e in events:
        out += a.tool_started(e[0]) if isinstance(e, tuple) else a.add(e)
    return out + a.flush()


LINE = WAITING["check_email"]
for events, wanted in (
    ((("check_email",), "Two emails."), [LINE, "Two emails."]),
    (("I'll check your emails.", ("check_email",), "Two emails."), [LINE, "Two emails."]),  # its own line is replaced
    ((("check_email",), ("read_email",), "Two emails."), [LINE, "Two emails."]),  # only once
    (("You had two.", ("read_email",), "It's a bill."), ["You had two.", "It's a bill."]),  # it is speaking already
    (("I'll turn it on.", ("set_lights",), "The light is on."), ["The light is on."]),  # too quick to need one
    (("I'll be here.",), ["I'll be here."]),
):
    if (got := spoken(*events)) != wanted:
        bad.append(events)
        print("FAIL ", events, "->", got)
if (got := spoken(("check_email",), "I can't.", look=lambda name, before: False)) != ["I can't."]:  # nothing will be looked up
    bad.append("refused")
    print("FAIL  refused ->", got)
loud, still = b"\x00\x10" * 1000, bytes(2 * 200)
if [len(pause_after(sound, 1000)) // 2 for sound in (loud, loud + still, loud + 5 * still, b"")] != [600, 400, 0, 0]:  # 1000 a second
    bad.append("pause")
    print("FAIL  the pause after a waiting line")
print(f"{len(FIVE) + len(GIVE) + 8 - len(bad)} of {len(FIVE) + len(GIVE) + 8} right")
sys.exit(bool(bad))
