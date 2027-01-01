"""Reads Gmail and Google Calendar for a given account, for the looks in the background (looks.py).

google_tools.py answers a question that someone asks now, and keeps whose account that is for the whole program. A look runs in
between, so nothing here uses that: the account is given once, and its sign-in never holds up a spoken question. Read-only, like the rest.
"""

import html
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from email.utils import getaddresses, parseaddr
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import google_tools as google

log = logging.getLogger("voice.looks")
MOST_FOUND = 2000  # emails in one look. More than that is a mistake, or a mailbox that needs another way
MOST_SLOWED = 120  # of six requests at the same time, so about five minutes
MOST_TEXT = 200_000  # characters of one email that are looked at


class SignIn(Exception):
    """Google wants them to sign in again, or was never connected."""


@dataclass
class Email:
    id: str
    thread: str
    at: float  # when it arrived, as seconds
    sender: str
    address: str
    subject: str
    text: str = ""  # only what is new in it, without the older messages it quotes
    labels: set = field(default_factory=set)

    @property
    def day(self) -> date:
        return date.fromtimestamp(self.at)

    @property
    def by_them(self) -> bool:
        """They wrote it to somebody else. A note to themselves is in the inbox too."""
        return "SENT" in self.labels and "INBOX" not in self.labels


# ---- the words of an email ----

_OLDER = re.compile(  # where the message that it answers begins
    r"^[ \t>]*(?:On\b.{5,250}?\bwrote:|-{2,} ?(?:Original|Forwarded) message ?-{2,}|_{10,}[ \t]*$|From:[^\n]{1,200}\n(?:[^\n]{0,200}\n){0,2}?(?:Sent|Date):)", re.I | re.M | re.S)
_QUOTE = re.compile(r"<blockquote\b|<div[^>]{0,300}(?:gmail_quote|yahoo_quoted|divRplyFwdMsg|appendonsend)", re.I)
_FORWARDED = re.compile(r"begin forwarded message|-{2,} ?forwarded message ?-{2,}", re.I)
_BREAK = re.compile(r"<(?:br|/p|/div|/tr|/h[1-6]|/li|/table)\b[^>]{0,300}>", re.I)


def new_words(payload: dict, subject="") -> str:
    """What this email itself says. A forwarded message stays, because there it is the point."""
    forwarded = re.match(r"\s*(?:fwd?|wg|tr)\s*:", subject, re.I)
    text, page = google._body(payload, "text/plain")[:MOST_TEXT], ""
    if len(text.split()) < 5:  # some shops only write "see the HTML version" there
        page = google._body(payload, "text/html")[:MOST_TEXT]
        cut = None if forwarded or _FORWARDED.search(page) else _QUOTE.search(page)
        page = page[:cut.start()] if cut and re.search(r"\w{3}", google._without_tags(page[:cut.start()])) else page
        text = html.unescape(google._without_tags(_BREAK.sub("\n", page))) or text
    if forwarded or _FORWARDED.search(text):
        text = re.sub(r"^[ \t>]+", "", text, flags=re.M)
    older = None if forwarded or _FORWARDED.search(text) else _OLDER.search(text)
    if older and "forwarded" not in older[0].lower() and re.search(r"\w{3}", text[:older.start()]):
        text = text[:older.start()]
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">"))
    text = re.sub(r"[\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff\u00ad\u034f]", "", re.sub(r"https?://\S+", "(link)", text))  # and characters that can't be seen
    return re.sub(r"\s+", " ", text).strip()


# ---- the account ----

class Mailbox:
    _access, _lock = {}, threading.Lock()  # refresh token -> (access token, until when)

    def __init__(self, file: Path):
        self.file, self.slowed = file, 0  # how often Google said that it is too much at once

    def _token(self, scope: str) -> str:
        try:
            sign_in = google.load_sign_in(self.file)
            if scope not in sign_in["scopes"]:
                raise SignIn
            key = sign_in["refresh_token"]
        except (google.NotConnected, KeyError):
            raise SignIn from None
        with self._lock:
            token, until = self._access.get(key, ("", 0))
        if time.time() > until:
            try:
                new = google.post_form(google.TOKEN_URL, grant_type="refresh_token", refresh_token=key, client_id=sign_in["client_id"], client_secret=sign_in["client_secret"])
            except HTTPError as e:
                if e.code in (400, 401):
                    raise SignIn from None
                raise
            token = new["access_token"]
            with self._lock:
                self._access[key] = token, time.time() + new.get("expires_in", 3600) - 60
        return token

    def _get(self, url: str, scope: str, **query) -> dict:
        waits = [1, 3]
        while True:
            wait = waits.pop(0) if waits else None
            try:
                with urlopen(Request(f"{url}?{urlencode(query, doseq=True)}", headers={"Authorization": f"Bearer {self._token(scope)}"}), timeout=20) as response:
                    return json.load(response)
            except HTTPError as e:
                if e.code == 401:
                    raise SignIn from None
                if e.code == 429 or e.code == 403 and b"ateLimitExceeded" in e.read(5000):  # too many at once. The allowance is by the minute
                    self.slowed += 1
                    if self.slowed > MOST_SLOWED:
                        raise
                    wait, waits = 15, waits or [1]
                elif wait is None or e.code not in (500, 502, 503, 504):
                    raise
            except OSError:  # the connection was cut off
                if wait is None:
                    raise
            time.sleep(wait)

    # ---- Gmail ----

    def find(self, search: str, anywhere=False) -> list[str]:
        """The IDs of all emails that match, over every page of results. anywhere: also spam and the trash."""
        ids, page = [], {}
        while len(ids) < MOST_FOUND:
            found = self._get(google.MESSAGES, google.GMAIL, maxResults=500, q=search, **({"includeSpamTrash": "true"} if anywhere else {}), **page)
            ids += [m["id"] for m in found.get("messages", [])]
            if not found.get("nextPageToken"):
                break
            page = {"pageToken": found["nextPageToken"]}
        else:
            log.warning("more than %s emails were found at once, so the oldest are left out", MOST_FOUND)
        return ids

    def answered(self, since: float) -> set[str]:
        """The conversations that they wrote something in since then. One request, so that it is quick."""
        found = self._get(google.MESSAGES, google.GMAIL, maxResults=100, q=f"in:sent after:{int(since)}")
        return {m["threadId"] for m in found.get("messages", [])}

    def _email(self, number: str, opened: bool) -> Email | None:
        query = {"format": "full"} if opened else {"format": "metadata", "metadataHeaders": ["From", "Subject"]}
        try:
            found = self._get(f"{google.MESSAGES}/{quote(number)}", google.GMAIL, **query)
        except HTTPError as e:
            if e.code == 404:  # deleted in the meantime
                return None
            raise
        head = google._head(found)
        sent_by = head.get("from", "unknown")
        return Email(found["id"], found.get("threadId", found["id"]), int(found["internalDate"]) / 1000, google._sender(sent_by), parseaddr(sent_by[:500])[1].lower()[:200],
                     " ".join(head.get("subject", "").split())[:150] or "(no subject)", new_words(found.get("payload", {}), head.get("subject", "")) if opened else "", set(found.get("labelIds", [])))

    def heads(self, ids: list[str]) -> list[Email]:
        """Who they are from and what about, the oldest first."""
        with ThreadPoolExecutor(6) as pool:
            return sorted((e for e in pool.map(lambda i: self._email(i, False), ids) if e), key=lambda e: e.at)

    def open(self, number: str) -> Email | None:
        return self._email(number, True)

    # ---- for writing one ----

    def me(self) -> str:
        """The address of this account."""
        return str(self._get("https://gmail.googleapis.com/gmail/v1/users/me/profile", google.GMAIL).get("emailAddress", "")).lower()

    def _some(self, search: str, most: int, *headers) -> list[dict]:
        """The headers of the newest emails that match."""
        ids = [m["id"] for m in self._get(google.MESSAGES, google.GMAIL, maxResults=most, q=search).get("messages", [])]
        with ThreadPoolExecutor(6) as pool:
            return [google._head(m) for m in pool.map(lambda i: self._get(f"{google.MESSAGES}/{quote(i)}", google.GMAIL, format="metadata", metadataHeaders=list(headers)), ids)]

    def people(self, name: str) -> dict:
        """address -> {name, known}, for everyone who may be meant. known: they have written to that address before."""
        found, name = {}, " ".join(re.sub(r"[^\w' -]", " ", name).split())[:60]
        if not re.search(r"\w", name):
            return {}
        for search, known, headers in ((f"in:sent to:({name})", True, ("To", "Cc")), (f"from:({name}) -in:sent", False, ("From",))):
            for head in self._some(search, 25, *headers):
                for called, address in getaddresses([head.get(h.lower(), "")[:5000] for h in headers]):
                    called, address = " ".join(called.split())[:60], address.strip().lower()
                    if address and google._alike(name, called, re.sub(r"[@._+-]", " ", address)) >= 0.8:
                        found.setdefault(address, {"name": called, "known": known})
        return found

    def wrote_to(self, address: str) -> bool:
        return any(address == found.strip().lower() for head in self._some(f"in:sent to:{address}", 5, "To", "Cc") for _, found in getaddresses([head.get("to", "")[:5000], head.get("cc", "")[:5000]]))

    def to_answer(self, address: str, about="") -> dict | None:
        """The newest email from this address, with what an answer needs."""
        about = " ".join(re.findall(r"[\w'-]+", about)[:8])
        ids = [m["id"] for m in self._get(google.MESSAGES, google.GMAIL, maxResults=10, q=f"from:{address} -in:sent {about}".strip()).get("messages", [])]
        # The search also finds somebody else who uses this address as their name, so the sender's own address decides.
        number = next((i for i in ids if (e := self._email(i, False)) and e.address == address), None)
        if not number:
            return None
        found = self._get(f"{google.MESSAGES}/{quote(number)}", google.GMAIL, format="full")
        head = google._head(found)
        return {"id": found["id"], "thread": found.get("threadId", ""), "message": head.get("message-id", "").strip()[:500], "references": " ".join(head.get("references", "").split())[-2000:],
                "from": parseaddr(head.get("from", "")[:500])[1].lower(), "back": parseaddr(head.get("reply-to", "")[:500])[1].lower(), "subject": " ".join(head.get("subject", "").split())[:150],
                "at": datetime.fromtimestamp(int(found["internalDate"]) / 1000).isoformat(timespec="minutes"), "text": new_words(found.get("payload", {}), head.get("subject", ""))[:6000]}

    # ---- Calendar ----

    def _calendars(self) -> list[str]:
        out, page = [], {}
        while True:
            found = self._get(f"{google.CALENDARS}/users/me/calendarList", google.CALENDAR, **page)
            out += [c["id"] for c in found.get("items", []) if c.get("selected")]
            if not found.get("nextPageToken"):
                return out
            page = {"pageToken": found["nextPageToken"]}

    @staticmethod
    def _event(event: dict) -> dict | None:
        mine = next((a for a in event.get("attendees", []) if a.get("self")), {})
        if event.get("status") == "cancelled" or mine.get("responseStatus") == "declined" or "start" not in event:
            return None
        start = event["start"].get("dateTime")
        return {"title": " ".join(event.get("summary", "Busy").split())[:100], "start": datetime.fromisoformat(start).astimezone().isoformat(timespec="minutes") if start else event["start"]["date"],
                "place": " ".join(event.get("location", "").split())[:100], "mine": bool(event.get("organizer", {}).get("self", True))}

    def events(self, first: date, days: int) -> dict:
        """The events of these days, by calendar and event ID. All of it, or an exception: half a list would look like cancelled events."""
        start = datetime.combine(first, datetime.min.time())
        found = {}
        for calendar in self._calendars():
            page = {}
            while True:
                got = self._get(f"{google.CALENDARS}/calendars/{quote(calendar, safe='')}/events", google.CALENDAR, singleEvents="true", orderBy="startTime", maxResults=250,
                                timeMin=start.astimezone().isoformat(), timeMax=(start + timedelta(days=days)).astimezone().isoformat(), **page)
                for event in got.get("items", []):
                    if kept := self._event(event):
                        found[f"{calendar} {event['id']}"] = kept
                if not got.get("nextPageToken"):
                    break
                page = {"pageToken": got["nextPageToken"]}
        return found

    def event(self, key: str) -> dict | None:
        """One event, wherever it is now. None if it was cancelled, declined or deleted."""
        calendar, number = key.rsplit(" ", 1)
        try:
            return self._event(self._get(f"{google.CALENDARS}/calendars/{quote(calendar, safe='')}/events/{quote(number, safe='')}", google.CALENDAR))
        except HTTPError as e:
            if e.code in (404, 410):
                return None
            raise
