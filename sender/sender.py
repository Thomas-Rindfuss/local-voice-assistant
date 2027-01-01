"""The only program that can send an email, and the only one that holds Google's permission for it.

It runs under a Windows account of its own (LOCAL SERVICE), in folders that the assistant can't change or read (see install.ps1).
The assistant can hand it an email. It sends only what one of the phones in config.json has signed with Face ID: the account, the recipient,
the subject and every word, one time (passkey.py). It checks that itself: nothing is sent without a signature over exactly that text.

    config.json     whose emails, from which address, and their phones' public keys. Only an administrator changes it
    client.json     the app at Google that the permission is for
    allowed-*.bin   Google's permission for each person. It can send and see the address of the account, nothing else
    journal.json    what was approved and what became of it, with a fingerprint instead of the text

Without "others": true in config.json it sends only to the person's own address.
"""

import base64
import ctypes
import hashlib
import http.client
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import SMTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent / "lib")]
import passkey

PORT = 8097
KEEP_S, MOST_A_DAY, MOST_KEPT, ALLOW_S = 86400, 20, 2000, 900
SCOPE = "https://www.googleapis.com/auth/gmail.send"
AUTH_URL, TOKEN_URL = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
ADDRESS = re.compile(r"[a-z0-9][a-z0-9'%+_.-]{0,63}@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
log = logging.getLogger("sender")


class Refused(Exception):
    """Why not, in plain words."""


class NoPermission(Exception):
    """Google wants them to allow it again."""


# ---- files ----

class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def crypt(data: bytes, lock: bool) -> bytes:
    """With this PC's own key, so that a stolen disk doesn't give it away. Who may read the file here is up to the folder's rights."""
    buffer, result = ctypes.create_string_buffer(data, len(data)), _Blob()
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    if not getattr(ctypes.windll.crypt32, "CryptProtectData" if lock else "CryptUnprotectData")(ctypes.byref(source), None, None, None, None, 1 | 4, ctypes.byref(result)):
        raise OSError("Windows couldn't encrypt or decrypt that")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(result.data)


def write(file: Path, content: bytes) -> None:
    temporary = file.with_suffix(".tmp")
    with temporary.open("wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    for left in range(20, -1, -1):
        try:
            return temporary.replace(file)
        except PermissionError:  # a virus scanner or a backup is looking at it
            if not left:
                raise
            time.sleep(0.05)


def post(url: str, content: bytes, kind: str, token="") -> dict:
    with urlopen(Request(url, content, {"Content-Type": kind, **({"Authorization": f"Bearer {token}"} if token else {})}), timeout=30) as response:
        return json.loads(response.read() or b"{}")


def form(**fields) -> tuple:
    return urlencode(fields).encode(), "application/x-www-form-urlencoded"


# ---- the email ----

def proper(draft) -> dict:
    """Exactly what can be sent, and nothing that isn't understood."""
    try:
        text = lambda value, most: isinstance(value, str) and len(value) <= most
        answers = draft["answers"]
        good = (set(draft) == {"id", "version", "account", "to", "subject", "text", "answers"} and type(draft["id"]) is int and type(draft["version"]) is int
                and isinstance(draft["to"], list) and len(draft["to"]) == 1 and all(text(a, 320) and ADDRESS.fullmatch(a) for a in [draft["account"], *draft["to"]])
                and text(draft["subject"], 300) and draft["subject"].strip() and "\n" not in draft["subject"] and "\r" not in draft["subject"] and text(draft["text"], 20000) and draft["text"].strip()
                and (answers is None or set(answers) == {"id", "thread", "message", "references"} and all(text(v, 4000) for v in answers.values())))
    except (TypeError, KeyError, AttributeError):
        good = False
    if not good:
        raise Refused("That isn’t an email that can be sent.")
    return draft


def fingerprint(draft: dict) -> str:
    return hashlib.sha256(json.dumps(draft, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def as_message(draft: dict) -> dict:
    """Plain text, made from what was signed and nothing else."""
    message, answers = EmailMessage(policy=SMTP), draft["answers"]
    message["From"], message["To"], message["Subject"] = draft["account"], draft["to"][0], draft["subject"]
    numbers = lambda value: re.findall(r"<[^<>\s]{1,250}>", value)
    if answers and (last := numbers(answers["message"])[:1]):
        message["In-Reply-To"] = last[0]
        message["References"] = " ".join(dict.fromkeys([*numbers(answers["references"])[-10:], last[0]]))
    message.set_content(draft["text"])
    content = message.as_bytes()
    read, plain = message_from_bytes(content, policy=SMTP), lambda text: text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    if (read["From"], read["To"], read["Subject"], plain(read.get_content())) != (draft["account"], draft["to"][0], draft["subject"], plain(draft["text"])):  # such as a subject with =?utf-8?...
        raise Refused("This email has characters that wouldn’t arrive as they are shown here. Please change its subject.")
    return {"raw": base64.urlsafe_b64encode(content).decode(), **({"threadId": answers["thread"]} if answers and answers["thread"] else {})}


class Sender:
    def __init__(self, folder: Path, post=post):
        self.folder, self.post = folder, post
        self.config = json.loads((folder / "config.json").read_text("utf-8"))
        self.lock, self.once, self.asked = threading.RLock(), {}, {}
        file = folder / "journal.json"
        self.journal = json.loads(file.read_text("utf-8")) if file.exists() else []
        for entry in self.journal:  # the PC stopped in between. "waiting" is from the version that waited ten seconds
            if entry["state"] in ("waiting", "sending"):
                entry["state"] = "stopped" if entry["state"] == "waiting" else "unclear"
        self.keep()
        for old in set(folder.glob("allowed-*.bin")) - {self.permission(who) for who in self.config["people"]}:  # of an account or a person that isn't set up any more
            old.unlink()

    def keep(self):
        self.journal = self.journal[-MOST_KEPT:]
        write(self.folder / "journal.json", json.dumps(self.journal).encode())

    def became(self, entry: dict, state: str):
        entry["state"] = state
        log.info("%s %s: %s", entry["id"], entry["print"][:16], state)
        self.keep()

    def person(self, who) -> dict:
        if not isinstance(who, str) or who not in self.config["people"]:
            raise Refused("Sending isn’t set up for this person.")
        return self.config["people"][who]

    def permission(self, who: str) -> Path:
        return self.folder / f"allowed-{hashlib.sha256(f"{who}\n{self.config['people'].get(who, {}).get('address', '')}".encode()).hexdigest()[:20]}.bin"

    # ---- what the assistant can ask for ----

    def do_status(self, who):
        known = who in self.config["people"]
        person = self.config["people"].get(who, {})
        return {"known": known, "address": person.get("address", ""), "phones": [p["id"] for p in person.get("passkeys", [])], "allowed": known and self.permission(who).exists(), "others": self.config.get("others") is True}

    def may(self, who, draft) -> dict:
        person, draft = self.person(who), proper(draft)
        if draft["account"] != person["address"]:
            raise Refused("This email is from another account than the one that sending was set up for.")
        if self.config.get("others") is not True and draft["to"] != [person["address"]]:
            raise Refused("Sending to other people isn’t switched on.")
        as_message(draft)
        return person

    def do_prepare(self, who, draft):
        """A number for one approval of this email, and what the phone signs."""
        self.may(who, draft)
        with self.lock:
            self.once = {k: v for k, v in self.once.items() if v[2] > time.monotonic()}
            once = secrets.token_urlsafe(24)
            self.once[who, draft["id"]] = (once, fingerprint(draft), time.monotonic() + passkey.GOOD_FOR_S)
        return {"challenge": passkey.b64(passkey.challenge(draft, once))}

    def do_approve(self, who, draft, given, id):
        """id: the assistant's number for it, so that it can ask about it even if the answer to this gets lost."""
        person = self.may(who, draft)
        if not isinstance(id, str) or not re.fullmatch(r"[\w-]{16,64}", id):
            raise Refused("Not possible.")
        with self.lock:
            once, seen, end = self.once.pop((who, draft["id"]), ("", "", 0))  # good for one try
            if not once or time.monotonic() > end or seen != fingerprint(draft):
                raise Refused("It was open for too long. Check it again.")
            phone = next((p for p in person["passkeys"] if isinstance(given, dict) and p["id"] == given.get("id")), None)
            if not phone:
                raise Refused("The sending program doesn’t know this phone.")
            passkey.check(given, phone, passkey.challenge(draft, once), self.config["origin"])
            if not self.permission(who).exists():
                raise Refused("Google hasn’t allowed sending yet.")
            before = next((e for e in self.journal if e["print"] == seen and e["state"] in ("sending", "sent", "unclear")), None)
            if before and before["state"] == "unclear":
                raise Refused("It may have been sent already, so it isn’t sent again. Look in your sent emails.")
            if before:  # approved twice, or the answer got lost: what became of the first one
                return {"id": before["id"]}
            if any(e["id"] == id for e in self.journal):
                raise Refused("Not possible.")
            if sum(e["at"] > time.time() - KEEP_S and e["state"] in ("sending", "sent", "unclear") for e in self.journal) >= MOST_A_DAY:
                raise Refused(f"{MOST_A_DAY} emails were sent in the last day. That is the limit.")
            entry = {"id": id, "print": seen, "at": time.time(), "state": "sending"}
            self.journal.append(entry)
            try:
                self.became(entry, "sending")  # on the disk first: if the PC stops now, it isn't sent a second time
            except OSError:
                self.journal.remove(entry)
                raise Refused("The sending program couldn’t write it down, so nothing was sent.") from None
        try:
            threading.Thread(target=self.send, args=(who, draft, entry), daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.became(entry, "failed")
            raise Refused("The PC is too busy, so nothing was sent. Try again.") from None
        return {"id": entry["id"]}

    def do_state(self, id):
        with self.lock:
            entry = next((e for e in self.journal if e["id"] == id), None)
        return {"state": entry["state"] if entry else "missing"}

    # ---- sending ----

    def send(self, who: str, draft: dict, entry: dict):
        try:
            try:
                content, token = json.dumps(as_message(draft)).encode(), self.token(who)
            except NoPermission:
                state = "permission"
            except (Refused, OSError, ValueError, KeyError, http.client.HTTPException) as e:
                log.warning("nothing was sent: %s", type(e).__name__)
                state = "failed"
            else:
                state = self.hand_over(who, content, token)
        except Exception as e:
            log.error("sending broke off: %s", type(e).__name__)
            state = "unclear"
        with self.lock:
            self.became(entry, state)

    def hand_over(self, who: str, content: bytes, token: str) -> str:
        try:
            self.post(SEND_URL, content, "application/json", token)
            return "sent"
        except HTTPError as e:
            log.warning("Google answered %s", e.code)
            if e.code == 401:
                self.permission(who).unlink(missing_ok=True)
                return "permission"
            return "failed" if e.code < 500 else "unclear"
        except URLError as e:  # it never got there, or it did and the answer was lost
            log.warning("no answer from Google: %s", type(e.reason).__name__)
            return "failed" if type(e.reason).__name__ in ("gaierror", "ConnectionRefusedError", "SSLCertVerificationError") else "unclear"
        except (OSError, ValueError, http.client.HTTPException) as e:
            log.warning("the answer from Google was lost: %s", type(e).__name__)
            return "unclear"

    def token(self, who: str) -> str:
        client, file = self.client(), self.permission(who)
        if not file.exists():
            raise NoPermission
        try:
            return self.post(TOKEN_URL, *form(grant_type="refresh_token", refresh_token=crypt(file.read_bytes(), False).decode(), client_id=client["client_id"], client_secret=client["client_secret"]))["access_token"]
        except HTTPError as e:
            if e.code in (400, 401):  # withdrawn or run out
                file.unlink(missing_ok=True)
                raise NoPermission from None
            raise

    # ---- Google's permission ----

    def client(self) -> dict:
        return json.loads((self.folder / "client.json").read_text("utf-8"))["web"]

    def do_allow(self, who):
        """Where they allow it, on Google's own page."""
        person, state, secret = self.person(who), secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        with self.lock:
            self.asked = {k: v for k, v in self.asked.items() if v[2] > time.monotonic()} | {state: (who, secret, time.monotonic() + ALLOW_S)}
        return {"state": state, "url": AUTH_URL + "?" + urlencode({
            "client_id": self.client()["client_id"], "redirect_uri": self.config["origin"] + "/allowed", "response_type": "code", "state": state, "scope": f"openid email {SCOPE}", "access_type": "offline",
            "prompt": "consent", "login_hint": person["address"], "code_challenge": passkey.b64(hashlib.sha256(secret.encode()).digest()), "code_challenge_method": "S256"})}

    def do_allowed(self, who, state, code):
        """Google's answer. It is of no use to anyone without the secret, which never leaves this program."""
        person = self.person(who)
        with self.lock:
            asked, secret, end = self.asked.pop(state, ("", "", 0)) if isinstance(state, str) else ("", "", 0)
        if asked != who or time.monotonic() > end or not isinstance(code, str):
            raise Refused("That took too long. Please try again.")
        client = self.client()
        try:
            got = self.post(TOKEN_URL, *form(grant_type="authorization_code", code=code, redirect_uri=self.config["origin"] + "/allowed", code_verifier=secret, client_id=client["client_id"], client_secret=client["client_secret"]))
            about = json.loads(passkey.raw(got["id_token"].split(".")[1]))  # straight from Google, so its signature adds nothing
        except (OSError, ValueError, KeyError, IndexError, http.client.HTTPException) as e:
            log.warning("the permission didn't come through: %s %s", type(e).__name__, getattr(e, "code", ""))
            raise Refused("Google didn’t confirm it. Please try again.") from None
        wrong = ""
        if str(about.get("email", "")).lower() != person["address"] or about.get("aud") != client["client_id"]:
            wrong = f"That was another Google account. Choose {person['address']}."
        elif SCOPE not in got.get("scope", "").split():
            wrong = "The box for sending email wasn’t ticked. Please try again and tick it."
        elif not got.get("refresh_token"):
            wrong = "Google didn’t give a lasting permission. Please try again."
        if wrong:  # not given back to Google, because that can also end the permission for reading. It is forgotten here
            raise Refused(wrong)
        write(self.permission(who), crypt(got["refresh_token"].encode(), True))
        log.info("sending was allowed for one person")
        return {"ok": True}


# ---- the door: only for programs on this PC ----

def door(sender: Sender, port=PORT) -> ThreadingHTTPServer:
    class Door(BaseHTTPRequestHandler):
        timeout = 15

        def do_POST(self):
            status, answer = 200, {}
            try:
                size = int(self.headers.get("Content-Length") or 0)
                sent = self.rfile.read(size) if 0 < size < 200_000 else b""  # also if it is refused, or Windows cuts the answer off
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" or self.headers.get("Origin") or self.headers.get("X-Assistant") != "1" or not sent:  # no web page can do this
                    raise Refused("Not allowed.")
                given = json.loads(sent)
                work = {"status": sender.do_status, "prepare": sender.do_prepare, "approve": sender.do_approve, "state": sender.do_state, "allow": sender.do_allow, "allowed": sender.do_allowed}.get(given.pop("do", ""))
                if not work:
                    raise Refused("Not possible.")
                answer = work(**given)
            except (Refused, passkey.Refused) as e:
                status, answer = 400, {"error": str(e)}
            except (TypeError, ValueError, AttributeError):
                status, answer = 400, {"error": "That isn’t possible."}
            except Exception as e:
                log.error("%s", type(e).__name__)
                status, answer = 500, {"error": "The sending program has a problem."}
            content = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        allow_reuse_address = False  # on Windows that would let another program listen there as well
        daemon_threads = True
    return Server(("127.0.0.1", port), Door)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    logging.basicConfig(filename=folder / "sender.log", level=logging.INFO, format="%(asctime)s %(message)s", encoding="utf-8")
    try:
        serving = door(Sender(folder), int(sys.argv[2]) if len(sys.argv) > 2 else PORT)
        log.info("ready")
        serving.serve_forever()
    except Exception:
        log.exception("it can't start")
        raise
