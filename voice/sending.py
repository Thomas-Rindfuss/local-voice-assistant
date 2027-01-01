"""Hands an approved email to the sending program (sender/sender.py) and asks what became of it. Nothing here can send one.

That program is a separate one, which the assistant can't change, and it checks the Face ID approval itself.
"""

import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import mailing

PORT = 8097
PROGRAM = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Local Personal Agent Sender"  # install.ps1 puts it there
_open = build_opener(ProxyHandler({})).open
NOT_RUNNING = "The sending program doesn’t answer, so nothing was sent."
BECAME = {"stopped": "The PC stopped before it was sent. Nothing was sent.", "failed": "It wasn’t sent: Google didn’t take it or couldn’t be reached. You can try again.",
          "permission": "It wasn’t sent: Google wants you to allow sending again. Tap Send it.", "unclear": "It isn’t clear whether it was sent. Look in your sent emails before you try again. This version won’t be sent a second time.",
          "missing": "It probably wasn’t sent: the sending program doesn’t know about it. Tap Send it again. If it did go out, it isn’t sent twice."}


class Off(mailing.Refused):
    """It isn't there."""


class Lost(Off):
    """It may have got the question, but there was no answer."""


def ask(what: str, **given) -> dict:
    try:
        with _open(Request(f"http://127.0.0.1:{PORT}", json.dumps({"do": what, **given}).encode(), {"Content-Type": "application/json", "X-Assistant": "1"}), timeout={"allowed": 65, "status": 3}.get(what, 5)) as response:
            return json.load(response)
    except HTTPError as e:
        try:
            said = str(json.load(e).get("error", ""))[:300]
        except (ValueError, AttributeError):
            said = ""
        raise mailing.Refused(said or NOT_RUNNING) from None
    except (OSError, ValueError) as e:
        raise (Off if isinstance(e, URLError) and isinstance(e.reason, ConnectionRefusedError) else Lost)(NOT_RUNNING) from None


def status(who: str) -> dict | None:
    """What it knows about this person, or None if it isn't there."""
    try:
        return ask("status", who=who)
    except mailing.Refused:
        return None


def way(who: str, draft: dict, phones: list[str]) -> tuple[str, str]:
    """What Send it does for this email now: "send", "allow" (Google has to allow it first), "off" (it can't be sent now) or "trial", and why."""
    if not PROGRAM.exists():
        return "trial", "A trial: sending isn’t set up on the PC, so nothing is sent, also after you approve it."
    found = status(who)
    if not found:
        return "off", "The sending program doesn’t answer, so this can’t be sent right now. Your email stays here. Try again in five minutes. If that doesn’t help, run “Set up sending” on the PC again."
    if not found["known"] or not set(phones) & set(found["phones"]):
        return "trial", "A trial: the sending program doesn’t know this phone yet, so nothing is sent. Run “Set up sending” on the PC again."
    if draft["account"] != found["address"]:
        return "trial", "A trial: sending was set up for another account, so nothing is sent. Run “Set up sending” on the PC again."
    if not found["others"] and draft["to"] != [found["address"]]:
        return "trial", "A trial: only emails to your own address are really sent now. For other people, run “Set up sending” on the PC again."
    return ("send", "") if found["allowed"] else ("allow", "Google hasn’t allowed sending yet. Send it takes you there first.")
