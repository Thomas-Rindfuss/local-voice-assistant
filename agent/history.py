"""What each person said and was told, kept on this PC for as long as they like, and a tool to look something up in it.

The model itself sees only the last 40 messages. One file for each person, in data/history.
"""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from strands import tool

import timers

MOST = 8  # results
COMMON = set("a an the i me my we our you your it its is are was were be do does did what when where which who how that this these those "
             "about to of in on at for from and or say said tell told ask asked talk talked talking last week yesterday conversation".split())


def _words(text: str) -> set:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[^\W_]+", text.lower())}


def key_of(person: str) -> str:
    """What a person's files are called. Two names with the same key are the same person."""
    return "".join(c if c.isalnum() else "-" for c in person.lower())


class History:
    def __init__(self, file: Path):
        self.file = file

    def add(self, said: str, reply: str) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": datetime.now().isoformat(timespec="seconds"), "said": said[:1000], "reply": reply.strip()[:1500]}
        with self.file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def search(self, words: str, days: int) -> str:
        wanted, since = _words(words) - COMMON, datetime.now() - timedelta(days=days)
        found = []
        for line in self.file.read_text(encoding="utf-8").splitlines() if self.file.exists() else []:
            try:
                item = json.loads(line)
                at = datetime.fromisoformat(item["at"])
                score = len(wanted & _words(item["said"] + " " + item["reply"]))
            except (ValueError, KeyError, TypeError):
                continue
            if at >= since and (score or not wanted):
                found.append((score, at, item))
        if not found:
            return f"Nothing about that in the last {days} days of saved conversations."
        best = sorted(sorted(found, key=lambda f: f[:2], reverse=True)[:MOST], key=lambda f: f[1])
        return "\n".join(f"{at:%A, %B} {at.day}, {timers.clock(at)}: they said \"{i['said'][:300]}\" and you replied \"{i['reply'][:400]}\"" for _, at, i in best)

    def tool(self):
        @tool
        def search_history(words: str = "", days: int = 30) -> str:
            """Look up earlier conversations with this person, from before the messages you can see. Use it when they ask what was
            said or discussed before, such as last week.

            Args:
                words: One to five words to look for. Leave empty for the latest exchanges.
                days: How many days to look back, 1 to 3650.
            """
            return self.search(words, max(1, min(3650, int(days))))

        return search_history
