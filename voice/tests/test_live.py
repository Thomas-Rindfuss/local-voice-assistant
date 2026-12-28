"""'live' as in 'not offline' is respelled for the voice; 'I live here' is left alone.

    python tests/test_live.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from speech import speakable

FIVE = ["The server is live.", "The update is now live.", "It's live!", "We're live.", "The site went live today.",
        "Your page will go live at noon.", "It will be live soon.", "Both servers are live.", "I have live weather data.",
        "There's live music tonight.", "Here is a live update.", "The game is broadcast live on TV.", "The change is **live** now.",
        "They are live.", "Live from Denver, it's the news.", "We are now live.", "You can watch the live stream.",
        "The system is currently live.", "Is it live or offline? It's not live.", "I'm going live."]
GIVE = ["I live here.", "Where do you live?", "People who live in Denver", "We now live in Denver.", "They all live nearby.",
        "Bears live in the forest.", "You can live on Main Street.", "Cats live about 15 years.", "I want to live there.",
        "She used to live in Tampa.", "They live there.", "You both live in Florida.", "The people that live next door",
        "How long do dogs live?", "He lives there and she lived here."]
bad = [t for t in FIVE if "yve" not in speakable(t)] + [t for t in GIVE if "yve" in speakable(t)]
for t in bad:
    print("FAIL ", t, "->", speakable(t))
print(f"{len(FIVE) + len(GIVE) - len(bad)} of {len(FIVE) + len(GIVE)} right")
sys.exit(bool(bad))
