"""The sending program with a made-up Google, and the way there from the phone app. Nothing goes out.

    python tests/test_sending.py
"""

import asyncio
import base64
import email
import email.policy
import hashlib
import io
import json
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import test_phone as p
from test_admin import engines, report

import google_tools
import mailing
import passkey
import phone
import sending
import test_admin as t

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sender"))
import sender as s
import setup

who, ME, ORIGIN = p.who, p.ME, f"https://{p.HOST}"
FOLDER = Path(tempfile.mkdtemp())
SECRET, NAME = ec.generate_private_key(ec.SECP256R1()), passkey.b64(b"phone one")
KEY = passkey.b64(SECRET.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))


class Google:
    """Stands in for Google."""

    def __init__(self):
        self.folder = self.written = None
        self.free = threading.Event()  # cleared: it takes its time
        self.free.set()
        self.sent, self.asked, self.wrong, self.wrong_token, self.account, self.scope = [], [], None, None, ME, f"openid email {s.SCOPE}"

    def __call__(self, url, content, kind, token=""):
        self.asked.append(url)
        if url == s.SEND_URL:
            self.written = self.folder and "sending" in (self.folder / "journal.json").read_text()
            self.free.wait(5)
            if self.wrong:
                raise self.wrong
            self.sent.append((json.loads(content), token))
            return {"id": "x"}
        if self.wrong_token:
            raise self.wrong_token
        given = {k: v[0] for k, v in parse_qs(content.decode()).items()}
        self.given = given
        if given["grant_type"] == "refresh_token":
            return {"access_token": "access"}
        about = passkey.b64(json.dumps({"email": self.account, "aud": "client"}).encode())
        return {"access_token": "access", "refresh_token": "lasting-made-up", "scope": self.scope, "id_token": f"a.{about}.c"}


def http(code):
    return HTTPError("x", code, "x", {}, io.BytesIO(b"{}"))


def folder(**more):
    here = Path(tempfile.mkdtemp(dir=FOLDER))
    (here / "config.json").write_text(json.dumps({"origin": ORIGIN, "others": False, "people": {who: {"address": ME, "passkeys": [{"id": NAME, "key": KEY}]}}} | more))
    (here / "client.json").write_text(json.dumps({"web": {"client_id": "client", "client_secret": "made-up"}}))
    return here


def mail(**more):
    return {"id": 1, "version": 1, "account": ME, "to": [ME], "subject": "Note", "text": "Buy milk ✓", "answers": None} | more


def sign(challenge, key=SECRET, name=NAME, flags=5, at=ORIGIN):
    about, said = hashlib.sha256(p.HOST.encode()).digest() + bytes([flags]) + bytes(4), json.dumps({"type": "webauthn.get", "challenge": challenge, "origin": at, "crossOrigin": False}).encode()
    return {"id": name, "about": passkey.b64(about), "client": passkey.b64(said), "signature": passkey.b64(key.sign(about + hashlib.sha256(said).digest(), ec.ECDSA(hashes.SHA256())))}


def no(work, *given):
    """Why it was refused, or nothing if it wasn't."""
    try:
        work(*given)
        return ""
    except (s.Refused, passkey.Refused) as e:
        return str(e)


def wait(one, number, state=None):
    end = time.monotonic() + 3
    while (now := one.do_state(number)["state"]) in ("waiting", "sending") and now != state and time.monotonic() < end:
        time.sleep(0.01)
    return now


def allow(one):
    state = one.do_allow(who)["state"]
    return one.do_allowed(who, state, "code")


def approve(one, draft):
    return one.do_approve(who, draft, sign(one.do_prepare(who, draft)["challenge"]), fresh())["id"]


def fresh():
    return secrets.token_urlsafe(18)


def alone():
    """The program by itself."""
    google, here = Google(), folder()
    google.folder = here
    one = s.Sender(here, google)
    report("without Google's permission nothing is sent", "allowed" in no(approve, one, mail()) and not google.sent)
    found = one.do_allow(who)
    asked = {k: v[0] for k, v in parse_qs(urlsplit(found["url"]).query).items()}
    report("it asks Google only for sending and the address", set(asked["scope"].split()) == {"openid", "email", s.SCOPE} and asked["redirect_uri"] == ORIGIN + "/allowed" and asked["login_hint"] == ME)
    report("a made-up answer from Google is refused", no(one.do_allowed, who, "other", "code") and no(one.do_allowed, "sam", found["state"], "code"))
    found = one.do_allow(who)
    one.do_allowed(who, found["state"], "code")
    report("the answer is used with the secret that never left", passkey.b64(hashlib.sha256(google.given["code_verifier"].encode()).digest()) == parse_qs(urlsplit(found["url"]).query)["code_challenge"][0])
    report("the permission is kept, and not readable", one.do_status(who)["allowed"] and b"lasting" not in next(here.glob("allowed-*")).read_bytes() and no(one.do_allowed, who, found["state"], "code"))

    report("an approved email is sent, and written down first", wait(one, approve(one, mail())) == "sent" and len(google.sent) == 1 and google.written)
    google.folder = None
    message = email.message_from_bytes(base64.urlsafe_b64decode(google.sent[0][0]["raw"]), policy=email.policy.default)
    report("with exactly what was signed", (message["From"], message["To"], message["Subject"], message.get_content().strip()) == (ME, ME, "Note", "Buy milk ✓") and not message["Cc"] and not message["Bcc"] and message.get_content_type() == "text/plain")
    report("and never a second time", wait(one, approve(one, mail())) == "sent" and len(google.sent) == 1 and len(one.journal) == 1)
    slipped = [what for what, more in {"somebody else": {"to": ["x@example.com"]}, "two": {"to": [ME, ME]}, "another account": {"account": "x@example.com"}, "a hidden recipient": {"bcc": ME}, "a second line in the subject": {"subject": "a\r\nBcc: x@example.com"}, "no text": {"text": ""}, "a subject that would arrive differently": {"subject": "Invoice =?utf-8?b?UEFJRA==?= x"}, "a name": {"to": [f"x <{ME}>"]}}.items()
               if not no(one.do_prepare, who, mail(id=2, **more)) or not no(one.do_approve, who, mail(id=2, **more), {}, fresh())]
    report("anything else than an email to their own address is refused", not slipped, slipped)

    draft = mail(id=3)
    for what, more in {"another key": {"key": ec.generate_private_key(ec.SECP256R1())}, "an unknown phone": {"name": "x"}, "nobody checked who it was": {"flags": 1}, "another page": {"at": "https://evil.example"}}.items():
        if not no(one.do_approve, who, draft, sign(one.do_prepare(who, draft)["challenge"], **more), fresh()):
            slipped.append(what)
    signed = sign(one.do_prepare(who, draft)["challenge"])
    slipped += [] if no(one.do_approve, who, draft | {"text": "Other"}, signed, fresh()) else ["other words"]
    once = one.do_prepare(who, draft)["challenge"]
    one.once = {k: (v[0], s.fingerprint(draft | {"text": "Other"}), v[2]) for k, v in one.once.items()}  # the same, but only the signature can tell
    slipped += [] if no(one.do_approve, who, draft | {"text": "Other"}, sign(once), fresh()) else ["other words, by signature"]
    slipped += [] if no(one.do_approve, who, draft, sign(passkey.b64(b"0" * 32)), fresh()) else ["a made-up number"]
    signed = sign(one.do_prepare(who, draft)["challenge"])
    one.do_prepare(who, draft)
    slipped += [] if no(one.do_approve, who, draft, signed, fresh()) else ["an older number"]
    signed = sign(one.do_prepare(who, draft)["challenge"])
    one.once = {k: (*v[:2], 0) for k, v in one.once.items()}
    slipped += [] if no(one.do_approve, who, draft, signed, fresh()) else ["too late"]
    report("only a genuine and fresh approval of these words counts", not slipped and len(google.sent) == 1, slipped)

    report("the same after all that, approved properly", wait(one, approve(one, draft)) == "sent" and len(google.sent) == 2)

    google.wrong, became = None, {}
    for n, (what, wrong) in enumerate({"400": http(400), "offline": URLError(ConnectionRefusedError()), "500": http(500), "cut off": URLError(ConnectionResetError()), "too slow": TimeoutError()}.items()):
        google.wrong = wrong
        became[what] = wait(one, approve(one, mail(id=10 + n)))
    google.wrong = None
    report("what went wrong is told apart", became == {"400": "failed", "offline": "failed", "500": "unclear", "cut off": "unclear", "too slow": "unclear"}, became)
    report("one that may have gone out isn't sent again, one that didn't can be", "may have been sent" in no(approve, one, mail(id=12)) and wait(one, approve(one, mail(id=10))) == "sent")
    google.wrong_token = http(400)
    report("a permission that was withdrawn is asked for again", wait(one, approve(one, mail(id=20))) == "permission" and not one.do_status(who)["allowed"])
    google.wrong_token = None
    google.account = "other@example.com"
    report("another account is refused", "another Google account" in no(allow, one) and not one.do_status(who)["allowed"])
    google.account, google.scope = ME, "openid email"
    report("and so is one without the box ticked", "ticked" in no(allow, one) and not one.do_status(who)["allowed"])
    google.scope = f"openid email {s.SCOPE}"
    allow(one)

    one.journal.append({"id": "held", "print": s.fingerprint(mail(id=30)), "at": time.time(), "state": "waiting"})  # from the version that waited ten seconds
    one.journal.append({"id": "half", "print": s.fingerprint(mail(id=31)), "at": time.time(), "state": "sending"})
    one.keep()
    sent, again = len(google.sent), s.Sender(here, google)
    report("after a restart nothing goes out by itself", (again.do_state("held")["state"], again.do_state("half")["state"], again.do_state("x")["state"]) == ("stopped", "unclear", "missing") and len(google.sent) == sent)
    report("and what may have gone out is still blocked", "may have been sent" in no(approve, again, mail(id=31)))
    left = s.MOST_A_DAY - sum(e["state"] in ("sent", "unclear") for e in again.journal)
    for n in range(left):
        wait(again, approve(again, mail(id=100 + n)))
    report("no more than twenty a day", "limit" in no(approve, again, mail(id=200)))
    kept = (here / "journal.json").read_text()
    report("what is kept holds no words and no address", "milk" not in kept and ME not in kept)
    answer = s.as_message(mail(answers={"id": "a", "thread": "t1", "message": "<m@example.com>\r\nBcc: x@example.com", "references": "<a@example.com> junk"}))
    message = email.message_from_bytes(base64.urlsafe_b64decode(answer["raw"]), policy=email.policy.default)
    report("an answer stays in its conversation, without extra lines", answer["threadId"] == "t1" and message["In-Reply-To"] == "<m@example.com>" and message["References"] == "<a@example.com> <m@example.com>" and not message["Bcc"])

    one = s.Sender(folder(), google)
    allow(one)
    keep, sent = s.write, len(google.sent)

    def full(file, content):
        raise OSError("disk full")
    s.write = full
    try:
        refused = no(approve, one, mail(id=300))
    finally:
        s.write = keep
    report("if it can't be written down, nothing is sent, and it can be tried again", "nothing was sent" in refused and wait(one, approve(one, mail(id=300))) == "sent" and len(google.sent) == sent + 1, refused)
    words, rough = ["", " ", "é", "✓", "=", "?=", "a b", "  x", "ü" * 40, "long " * 12, "<a@b.c>", ",", '"'], []
    for n in range(200):
        subject = " ".join(secrets.choice(words) for _ in range(6)).strip() or "x"
        if no(one.do_prepare, who, mail(subject=subject)):
            rough.append(subject)
    report("ordinary subjects arrive as they are", not rough, rough[:3])
    moved = folder(people={who: {"address": "new@example.com", "passkeys": []}})
    (moved / one.permission(who).name).write_bytes(one.permission(who).read_bytes())
    report("another account needs its own permission, and the old one is gone", not s.Sender(moved, google).do_status(who)["allowed"] and not list(moved.glob("allowed-*")))
    wide = s.Sender(folder(others=True), google)
    allow(wide)
    to, sent = mail(to=["nina@example.com"]), len(google.sent)
    report("with that switched on, an approved email goes to anybody", wait(wide, approve(wide, to)) == "sent" and "nina@example.com" in base64.urlsafe_b64decode(google.sent[-1][0]["raw"]).decode())
    other = sign(wide.do_prepare(who, to | {"id": 2})["challenge"])
    report("but not to another address than the one approved", no(wide.do_approve, who, to | {"id": 2, "to": ["sam@example.com"]}, other, fresh()) and len(google.sent) == sent + 1)


async def together():
    """From the phone app to the made-up Google and back."""
    google, here = Google(), folder()
    one = s.Sender(here, google)
    serving = s.door(one, 0)
    threading.Thread(target=serving.serve_forever, daemon=True).start()
    sending.PORT, sending.PROGRAM = serving.server_port, here
    scale, sender = p.Tailscale(), p.Sender()
    p.a_mailing()
    phone.app.state.phone = app = phone.Phone(engines, scale, sender)
    app.look(True)
    await app.link(app.code_for(who).split("=")[1], ME, "Alex")
    app.state["links"][who]["passkeys"] = [{"id": NAME, "key": KEY}]
    app.mailing._who = lambda: (who, "Alex", google_tools.TOKEN_FILE)

    async def write(to):
        await app.mailing.draft(to, "buy milk")
        return mailing.load(who)[-1]["id"]
    number = await write("me")
    async with p.web() as c:
        await c.post("/api/alerts", json={"on": p.a_phone()[0]})
        see = lambda n: c.get(f"/api/drafts/{n}")
        shown = (await see(number)).json()
        report("without permission, the phone goes to Google first", shown["way"] == "allow" and shown["to"] == [ME], (shown["way"], shown["why"]))
        asked = (await c.post(f"/api/drafts/{number}/allow", json={"version": 1})).json()
        state = parse_qs(urlsplit(asked["url"]).query)["state"][0]
        report("somebody who isn't linked can't finish it", (await p.web(login=p.OTHER).get(f"/allowed?state={state}&code=x")).status_code == 403)
        back = await c.get(f"/allowed?state={state}&code=x", headers={"sec-fetch-site": "cross-site"})
        shown = (await see(number)).json()
        report("and comes back to the email, which still waits", back.status_code == 303 and back.headers["location"] == f"/#draft={number}" and shown["way"] == "send" and "Nothing was sent yet" in shown["note"] and not google.sent, (back.status_code, shown["way"]))
        report("the address from Google works once", (await c.get(f"/allowed?state={state}&code=x")).status_code == 400)
        state = parse_qs(urlsplit((await c.post(f"/api/drafts/{number}/allow", json={"version": 1})).json()["url"]).query)["state"][0]
        await c.get(f"/allowed?state={state}&error=access_denied")
        report("if they say no there, nothing changes", "nothing was changed" in (shown := (await see(number)).json())["note"] and shown["way"] == "send")

        do = lambda n, step, given: c.post(f"/api/drafts/{n}/{step}", json={"version": 1, **given})
        report("a wrong signature doesn't get through", (await do(number, "approve", {"way": "send", **sign(shown["challenge"], key=ec.generate_private_key(ec.SECP256R1()))})).status_code == 400 and not mailing.load(who)[-1].get("going"))
        shown = (await see(number)).json()
        google.free.clear()
        going = (await do(number, "approve", {"way": "send", **sign(shown["challenge"])})).json()["going"]
        report("while it is on its way, nothing else can be done with it", [(await do(number, step, {"words": "x", "text": "x", "subject": "x"})).status_code for step in ("decline", "comment", "edit", "approve")] == [409] * 4 and [d["going"] for d in (await c.get("/api/home")).json()["drafts"]] == [True] and (await c.get(f"/api/going/{going}")).json()["state"] == "")
        google.free.set()
        await p.until(lambda: app.ended.get(going))
        await p.until(lambda: not mailing.load(who))
        report("and then it is sent, once, and the draft is gone", (await c.get(f"/api/going/{going}")).json()["state"] == "sent" and len(google.sent) == 1 and not mailing.load(who))
        lines = [m["text"] for m in app.chat(who).messages]
        report("with one line in the chat, and none before that", len(lines) == 1 and lines[0].startswith(f"Sent to {ME}: "), lines)

        google.wrong, number = http(400), await write("me")
        shown = (await see(number)).json()
        going = (await do(number, "approve", {"way": "send", **sign(shown["challenge"])})).json()["going"]
        await p.until(lambda: app.ended.get(going))
        await p.until(lambda: not mailing.load(who)[-1].get("going"))
        report("if Google doesn't take it, it waits and says so", "wasn’t sent" in (await see(number)).json()["note"])
        await p.until(lambda: sender.sent)
        report("and the phone gets an alert, also right after the app was open", "An email wasn’t sent." in str(sender.sent[-1:]), sender.sent[-1:])
        google.wrong = None
        await do(number, "decline", {})

        number, real = await write("me"), sending.ask

        def lost(what, **given):
            found = real(what, **given)
            if what == "approve":
                raise sending.Lost("x")
            return found
        sending.ask = lost
        shown = (await see(number)).json()
        before = len(google.sent)
        going = (await do(number, "approve", {"way": "send", **sign(shown["challenge"])})).json()["going"]
        await p.until(lambda: app.ended.get(going))
        await p.until(lambda: not mailing.load(who))
        sending.ask = real
        report("if the answer gets lost, it still finds out that it was sent", app.ended[going] == "sent" and len(google.sent) == before + 1)

        def away(what, **given):
            if what in ("approve", "state"):
                raise sending.Lost("x")
            return real(what, **given)
        number = await write("me")
        for what, asks, became in (("it never got there", lambda what, **given: (_ for _ in ()).throw(sending.Lost("x")) if what == "approve" else real(what, **given), "missing"), ("it stopped answering", away, "unclear")):
            sending.ask, phone.MISSING_S, phone.SILENT_S = asks, 0.2, 0.2
            sender.sent.clear()
            shown = (await see(number)).json()
            going = (await do(number, "approve", {"way": "send", **sign(shown["challenge"])})).json()["going"]
            await p.until(lambda: app.ended.get(going))
            await p.until(lambda: not mailing.load(who)[-1].get("going"))
            sending.ask = real
            await p.until(lambda: "clear" in str(sender.sent[-1:]))
            report(f"{what}: the email waits, and they are told", app.ended[going] == became and mailing.load(who)[-1]["note"] and "clear" in str(sender.sent[-1:]), app.ended[going])
        signs = lambda shown: sign(shown["challenge"])
        sending.PORT, port = 9, sending.PORT
        shown = (await see(number)).json()
        tried = [(await do(number, "approve", {"way": way, **signs(shown)})).status_code for way in ("trial", "send")]
        report("while the program is off, the email can't be approved and stays", shown["way"] == "off" and tried == [409, 400] and not mailing.load(who)[-1].get("going"), (shown["way"], tried))
        sending.PORT = port
        report("an email that can be sent isn't taken for a trial", (await do(number, "approve", {"way": "trial", **signs((await see(number)).json())})).status_code == 409 and mailing.load(who))
        await do(number, "decline", {})
        number = await write("nina@example.com")
        shown = (await see(number)).json()
        report("with an older setup, an email to somebody else stays a trial", shown["way"] == "trial" and "your own address" in shown["why"])
        before = len(google.sent)
        report("also if the app asks for more", (await do(number, "approve", {"way": "send", **sign(shown["challenge"])})).status_code == 400 and len(google.sent) == before)
        one.config["others"] = True
        shown = (await see(number)).json()
        going = (await do(number, "approve", {"way": "send", **sign(shown["challenge"])})).json()["going"]
        await p.until(lambda: not mailing.load(who))
        report("after setting it up again it is sent", shown["way"] == "send" and app.ended[going] == "sent" and len(google.sent) == before + 1)
        found, p.Box.found = p.Box.found, {"x9@evil.example": {"name": "Nina Park nina@example.com", "known": False}}
        await app.mailing.draft("Nina", "I am on my way")
        p.Box.found = found
        number = mailing.load(who)[-1]["id"]
        shown = (await see(number)).json()
        report("a stranger's name isn't shown as if it were the address", shown["to"] == ["x9@evil.example"] and not shown["name"] and "x9@evil.example is from an email that somebody sent you" in shown["warnings"][0] and "Nina Park" not in str((await c.get("/api/home")).json()["drafts"]), shown["warnings"])
        await do(number, "decline", {})
        report("what looks like nothing is left out, and emojis stay", mailing.clean("a\u3164b\u2800c\u034fd\ufe0fe\U000e0101 \u2764\ufe0f 1\ufe0f\u20e3", 50) == "abcde \u2764\ufe0f 1\ufe0f\u20e3")
        app.state["links"][who]["passkeys"] = [{"id": "new", "key": KEY}]
        number = await write("me")
        report("a phone that the program doesn't know: a trial, with what to do", "Set up sending" in (await see(number)).json()["why"])
        import httpx
        here = f"http://127.0.0.1:{sending.PORT}"
        async with httpx.AsyncClient() as web:
            codes = [(await web.post(here, json={"do": "status", "who": who}, headers=h)).status_code for h in ({}, {"X-Assistant": "1", "Origin": "https://evil.example"}, {"X-Assistant": "1", "Host": "evil.example"}, {"X-Assistant": "1"})]
        report("no website can talk to it", codes == [400, 400, 400, 200], codes)
        serving.shutdown()
        serving.server_close()
        sending.PROGRAM = Path("not installed")
        report("without the program it is a trial", (await see(number)).json()["way"] == "trial")


def installed():
    """What gets installed runs by itself, with its own Python. Without the administrator's part."""
    import socket
    import subprocess
    to = Path(tempfile.mkdtemp(dir=FOLDER))
    redirect = ORIGIN + "/allowed"
    down = Path(tempfile.mkdtemp(dir=FOLDER))
    (down / "client_secret_1.json").write_text(json.dumps({"installed": {"client_id": "x"}}))
    (down / "client_secret_2.json").write_text(json.dumps({"web": {"client_id": "x", "client_secret": "y", "redirect_uris": ["https://else.example"]}}))
    report("a wrong file from Google is pointed out", setup.client_file(redirect, down)[0] is None and "client_secret_2" in setup.client_file(redirect, down)[1])
    (down / "client_secret_3.json").write_text(json.dumps({"web": {"client_id": "x", "client_secret": "y", "redirect_uris": [redirect]}}))
    file = setup.client_file(redirect, down)[0]
    setup.stage(to, setup.settings(ORIGIN, {who: {"address": ME, "passkeys": [{"id": NAME, "key": KEY}]}}), file)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        sending.PORT = free.getsockname()[1]
    python = to / "program" / "python" / "python.exe"
    running = subprocess.Popen([str(python), "-I", "-B", str(to / "program" / "app" / "sender.py"), str(to / "data"), str(sending.PORT)], cwd=to, env={"SystemRoot": r"C:\Windows"})
    try:
        end = time.monotonic() + 15
        while not (found := sending.status(who)) and running.poll() is None and time.monotonic() < end:
            time.sleep(0.2)
        report("the installed program answers", bool(found) and found["address"] == ME and found["others"], found)
        report("and asks for a signature", "phone" in no_from(lambda: (sending.ask("prepare", who=who, draft=mail()), sending.ask("approve", who=who, draft=mail(), given={}, id=fresh()))[1]))
        size = sum(f.stat().st_size for f in to.rglob("*") if f.is_file()) / 1e6
        print(f"      ({size:.0f} MB)")
    finally:
        running.kill()
        running.wait()


def no_from(work):
    try:
        work()
        return ""
    except mailing.Refused as e:
        return str(e)


if __name__ == "__main__":
    alone()
    asyncio.run(together())
    installed()
    print(f"{t.failures} failed")
    import shutil
    shutil.rmtree(FOLDER, ignore_errors=True)
    sys.exit(bool(t.failures))
