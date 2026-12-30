"""The activity log: for each request, what was heard, what was decided and what each step did, to answer "why did it do that?".

One file for each day, in agent/data/activity, on this PC only. Days that are older than the setting are deleted.

Of a request that read email, the calendar or earlier conversations, only the names of the tools and the times are kept. What the
assistant said about them stays in its conversation, so later requests there can repeat it: of those, what the model thought and
said isn't kept either, nor what it gave to tools that take free text. An unknown voice's conversation isn't saved anywhere, so
its words aren't kept here either.

With "activity_full_details" on, all of that is kept as well, in plain text and for everybody, for finding out
what went wrong. The page has no sign-in, so it can't know who is looking.
"""

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

from guard import PRIVATE

log = logging.getLogger("voice.activity")

PLAIN = {"set_lights", "list_lights", "set_fan", "list_fans", "get_time"}  # nothing private in what they are given
HEARD, THOUGHT, GIVEN, RESULT = 1000, 12000, 2000, 4000  # characters kept of each
FULL_RESULT = 16000  # with full details: all the email text that the model can get at once


def _short(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most] + " …"


def reads_private(messages: list) -> bool:
    """Whether this conversation has something in it about email, the calendar or earlier conversations."""
    return any(part.get("toolUse", {}).get("name") in PRIVATE for m in messages for part in m.get("content", []))


class Entry:
    """One request, while it is being answered."""

    def __init__(self, heard="", place="", person=None, voice="", private_before=False, by="model", routine="", unknown=False, full=False):
        """voice: how alike the voice was to each profile. private_before: the conversation can repeat something private.
        unknown: there are voice profiles, and this voice is none of them.
        full: keep everything, also what is private."""
        self.at, self.began = datetime.now(), time.perf_counter()
        self.heard, self.place, self.person, self.voice, self.private_before = heard, place, person, voice, private_before
        self.by, self.routine, self.unknown = by, routine, unknown
        self.full, self.most = full, FULL_RESULT if full else RESULT
        self.steps, self.names, self.said, self.trouble, self.stopped = [], set(), "", "", False
        self.step_began, self.thought, self.wrote, self.waiting = self.began, "", "", {}

    def next_step(self):
        self.step_began, self.thought, self.wrote = time.perf_counter(), "", ""

    def saw(self, event: dict):
        """Take what matters from the agent's events. The text is copied now, because the guard removes some of it afterwards."""
        self.said += event.get("data", "")
        self.wrote += event.get("data", "")
        self.trouble += event.get("trouble", "")
        self.thought += event.get("reasoningText") or ""
        if use := event.get("event", {}).get("contentBlockStart", {}).get("start", {}).get("toolUse"):
            self.names.add(use["name"])
        message = event.get("message")
        if not isinstance(message, dict):
            return
        now = time.perf_counter()
        if message.get("role") == "assistant":
            self.steps.append({"kind": "model", "seconds": round(now - self.step_began, 2), "thinking": _short(self.thought.strip(), THOUGHT),
                               "said": _short(self.wrote.strip(), RESULT)})
            for part in message.get("content", []):
                if use := part.get("toolUse"):
                    self.names.add(use["name"])
                    step = self.waiting[use["toolUseId"]] = self._tool(use["name"], use.get("input"))
                    self.steps.append(step)
            self.next_step()
            return
        done = [part["toolResult"] for part in message.get("content", []) if "toolResult" in part]
        for result in done:
            if step := self.waiting.pop(result["toolUseId"], None):
                step["result"] = _short(" ".join(c.get("text", "") for c in result["content"]), self.most)
                step["seconds"] = round(now - self.step_began, 2)
                step["failed"] = result.get("status") == "error"
                step["together"] = len(done) > 1
        if done:
            self.next_step()

    @staticmethod
    def _tool(name, given, result=""):
        try:
            given = json.dumps(given or {}, ensure_ascii=False)
        except (TypeError, ValueError):
            given = str(given)
        return {"kind": "tool", "name": name, "input": _short(given, GIVEN), "result": _short(result, RESULT)}

    def did(self, calls: list):
        """The rules did this, without the model. calls are (tool, input, result)."""
        seconds = round(time.perf_counter() - self.step_began, 2)
        for name, given, result in calls:
            self.names.add(name)
            self.steps.append({**self._tool(name, given, result), "seconds": seconds, "together": len(calls) > 1, "failed": False})
        self.next_step()

    def note(self, text: str):
        """Something that was decided along the way, in plain words."""
        self.steps.append({"kind": "note", "text": text})

    def finished(self) -> dict:
        """What is kept of it."""
        private, unknown = bool(self.names & PRIVATE) and not self.full, self.unknown and not self.full
        if self.thought.strip():  # it was stopped while it was thinking
            self.steps.append({"kind": "model", "seconds": round(time.perf_counter() - self.step_began, 2),
                               "thinking": _short(self.thought.strip(), THOUGHT), "said": _short(self.wrote.strip(), RESULT)})
            self.next_step()
        kept = {
            "id": f"{self.at.timestamp():.6f}", "at": self.at.isoformat(timespec="seconds"), "seconds": round(time.perf_counter() - self.began, 2),
            "by": self.by, "place": self.place, "person": self.person, "voice": self.voice, "routine": self.routine,
            "stopped": self.stopped, "private": private, "unknown": unknown, "full": self.full, "tools": sorted(self.names),
        }
        if self.full:  # what would have been left out. helper_voice.py doesn't tell it aloud
            kept["sensitive"] = bool(self.names & PRIVATE) or self.unknown or self.private_before and self.by != "rule"
        if private:
            steps = [{k: v for k, v in s.items() if k in ("kind", "name", "seconds", "together")} for s in self.steps if s["kind"] != "note"]
            return {**kept, "trouble": bool(self.trouble) and "Something went wrong.", "steps": steps}
        steps, held = self.steps, unknown or self.private_before and self.by != "rule" and not self.full
        if held:
            steps = [{k: v for k, v in s.items() if k not in ("thinking", "said") and (k not in ("input", "result") or s.get("name") in PLAIN)}
                     for s in steps]
        return {**kept, "heard": "" if unknown else _short(self.heard, HEARD), "said": "" if held else _short(self.said.strip(), RESULT), "held_back": held,
                "trouble": "Something went wrong." if held and self.trouble else _short(self.trouble.strip(), 500), "steps": steps}


class Activity:
    def __init__(self, data, days: int):
        self.folder, self.days, self.lock = data / "activity", days, threading.RLock()  # Windows can't delete a file that is being read

    def add(self, entry: Entry):
        """Nothing that goes wrong here may get in the way of an answer."""
        try:
            self.prune()
            if not self.days:
                return
            self.folder.mkdir(parents=True, exist_ok=True)
            with self.lock, (self.folder / f"{entry.at:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry.finished(), ensure_ascii=False) + "\n")
        except Exception:
            log.exception("the activity log couldn't be written")

    def _files(self) -> list[tuple]:
        """[(day, file)], the newest first."""
        found = []
        for file in self.folder.glob("*.jsonl"):
            try:
                found.append((date.fromisoformat(file.stem), file))
            except ValueError:
                continue
        return sorted(found, reverse=True)

    def prune(self, today: date | None = None):
        """Delete the days that are too old. A setting of 7 keeps today and the 6 days before it."""
        oldest = (today or date.today()) - timedelta(days=self.days - 1)
        for day, file in self._files():
            if day < oldest:
                try:
                    with self.lock:
                        file.unlink(missing_ok=True)
                except OSError:
                    log.exception("an old day of the activity log couldn't be deleted yet")

    def clear(self):
        """Raises OSError if another program has one of the files open."""
        with self.lock:
            for _, file in self._files():
                file.unlink(missing_ok=True)

    def read(self, before: str = "", words: str = "", by: str = "", place: str | None = None, most: int = 40) -> tuple[list[dict], bool]:
        """(the newest entries that fit, whether there are more). before is the id of the last one that was shown."""
        self.prune()
        found, words = [], words.lower().split()
        for _, file in self._files():
            with self.lock:
                text = file.read_text(encoding="utf-8") if file.exists() else ""
            for line in reversed(text.splitlines()):
                try:
                    item = json.loads(line)
                    if before and float(item["id"]) >= float(before):
                        continue
                    if by and item["by"] != by or place is not None and item["place"] != place:
                        continue
                    text = " ".join(str(item.get(k) or "") for k in ("heard", "said", "person", "routine")) + " " + " ".join(item["tools"])
                except (ValueError, KeyError, TypeError):
                    continue
                if all(w in text.lower().replace("_", " ") for w in words):
                    if len(found) == most:
                        return found, True
                    found.append(item)
        return found, False
