"""Connect the agent to Gmail and Google Calendar, for reading only. Run it with "Connect Google.cmd".

With voice profiles, each person can connect their own account. Run it once for each of them.

You sign in on Google's own page in your browser. This program never sees your password.
"""

import base64
import hashlib
import json
import secrets
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

import google_tools as google

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
WAIT_S = 300
LOCAL = "http://localhost:8099/google"  # where Google sends the browser back to, if one client is used for reading and for sending (set_up.py)
VOICES = Path(__file__).resolve().parent / "data" / "voices"
STEPS = f"""
First you create an OAuth 2.0 Client ID on Google's website for developers, https://console.cloud.google.com
Do this once, signed in to the Google account to read.
It costs nothing. If Google offers a free trial or asks for a card, you can skip that.

 1. Open https://console.cloud.google.com/projectcreate and create a project, e.g. "Home assistant".
    On every page after this, check that its name is the one shown at the top.
 2. Switch on both of these for it:
      https://console.cloud.google.com/apis/library/gmail.googleapis.com
      https://console.cloud.google.com/apis/library/calendar-json.googleapis.com
 3. Open https://console.cloud.google.com/auth/overview and press Get started.
      App name: anything. Audience: External. Email: yours.
      No Get started button? Then this may be done already: go on with step 4.
 4. Open https://console.cloud.google.com/auth/audience
      It should say External. If the status is Testing, press Publish app. Otherwise Google signs you out every 7 days.
      You don't need to have the app verified for your own use.
 5. Open https://console.cloud.google.com/auth/clients and press Create client.
      Application type: Desktop app. Name: anything.
      Leave "Use this client for an AI-powered agent" unticked. It is meant for Google's MCP tools, which this doesn't use.
 6. A window shows the client ID and secret. Press Download JSON BEFORE you press OK, because the secret can't be seen
    or downloaded again after that. If you missed it, delete the client and create another.
      Keep the file and the secret to yourself: don't paste them into a chat, an email or a website.
 7. Put that file in this folder:
      {google.FOLDER}
 8. Run Connect Google again.

You do this only once. Everyone else in your home can use the same app to connect their own account.
"""

NOTICE = """
Before you connect: this is optional, and it is your choice.

 - Anyone who can open the assistant's web page on this PC can try routines that read this email and calendar, and see the
   answer. Connect it only if you trust the people who use this PC.
 - From then on, the assistant looks at this email and calendar by itself, three times a day, and puts what matters on this
   person's task list. It never sends or changes anything. You can switch that off at the bottom of the Tasks page.
 - What is in the emails and the calendar can show up in the activity log while "Full details, for debugging" is switched
   on under Settings. It is off unless someone switches it on. Without it, the log keeps only that they were read, and when.
   What it says when someone asks "what's new?" is always in the log.
 - What the assistant tells you about them is also kept in its saved conversation.
 - The log, the conversations and the language model are all on this PC. Nothing of them goes to the cloud.

To undo it later, delete its file in agent\\google, and remove the app's access at https://myaccount.google.com/connections
"""


def client() -> dict | None:
    google.FOLDER.mkdir(exist_ok=True)
    files = sorted(google.FOLDER.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    for file in files:
        found = json.loads(file.read_text(encoding="utf-8"))
        if found.get("installed"):
            return found["installed"]
        if LOCAL in found.get("web", {}).get("redirect_uris", []):
            return {**found["web"], "redirect": LOCAL}
    if files:
        sys.exit(f"The file from Google doesn't fit. It has to be for a Desktop app, or for a Web application with this redirect address: {LOCAL}")
    return None


def sign_in(details: dict, open_page=webbrowser.open) -> dict:
    state, verifier, answer = secrets.token_urlsafe(24), secrets.token_urlsafe(64), {}

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            ours = secrets.compare_digest(query.get("state", ""), state)
            if ours:
                answer.update(query)
            self.send_response(200 if ours else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"You can close this page and go back to the Connect Google window." if ours else b"Not found")

        def log_message(self, *args):
            pass  # the address holds the sign-in code

    fixed = details.get("redirect")
    try:
        server = HTTPServer(("127.0.0.1", urlparse(fixed).port if fixed else 0), Page)
    except OSError:
        sys.exit(f"Another program uses port {urlparse(fixed).port}. Close it and try again." if fixed else "No port is free. Try again.")
    server.timeout = 1
    redirect = fixed or f"http://127.0.0.1:{server.server_port}"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    open_page(AUTH_URL + "?" + urlencode({
        "client_id": details["client_id"], "redirect_uri": redirect, "response_type": "code", "state": state,
        "scope": f"{google.GMAIL} {google.CALENDAR}", "access_type": "offline", "prompt": "select_account consent",
        "code_challenge": challenge, "code_challenge_method": "S256",
    }))
    end = time.monotonic() + WAIT_S
    while not answer and time.monotonic() < end:
        server.handle_request()
    server.server_close()
    if "code" not in answer:
        sys.exit("You weren't signed in, so nothing was changed. Run Connect Google to try again.")
    got = google.post_form(google.TOKEN_URL, grant_type="authorization_code", code=answer["code"], redirect_uri=redirect,
                           code_verifier=verifier, client_id=details["client_id"], client_secret=details["client_secret"])
    if left := got.get("refresh_token_expires_in"):
        print(f"\nNote: Google will end this sign-in after {round(left / 86400)} days, because the app's status is still Testing.")
        print("Press Publish app on https://console.cloud.google.com/auth/audience and run Connect Google again.")
    return {"client_id": details["client_id"], "client_secret": details["client_secret"],
            "refresh_token": got["refresh_token"], "scopes": got.get("scope", "").split(), "access_token": got["access_token"]}


def address_of(access_token: str, scopes: list) -> str:
    """Which account it is, such as ann@gmail.com."""
    url, field = ("https://gmail.googleapis.com/gmail/v1/users/me/profile", "emailAddress") if google.GMAIL in scopes else \
        (f"{google.CALENDARS}/calendars/primary", "id")
    try:
        with urlopen(Request(url, headers={"Authorization": f"Bearer {access_token}"}), timeout=15) as response:
            return json.load(response)[field]
    except (OSError, ValueError, KeyError):
        return ""


def people() -> list[str]:
    """Everyone with a voice profile."""
    return sorted(p.name for p in VOICES.glob("*/") if not p.name.startswith("."))


def connected(person: str) -> str:
    try:
        return google.load_sign_in(google.file_of(person)).get("address") or "yes"
    except google.NotConnected:
        return ""


def choose(names: list[str], ask) -> str:
    for number, name in enumerate(names, 1):
        print(f"  {number}. {name}{f' (connected: {address})' if (address := connected(name)) else ''}")
    while True:
        answer = ask("Type the number, or press Enter to stop: ").strip()
        if not answer:
            sys.exit("Nothing was changed.")
        if answer.isdigit() and 1 <= int(answer) <= len(names):
            return names[int(answer) - 1]


def agreed(ask, question: str) -> bool:
    return ask(f"{question} (y/n) ").strip().lower() in ("y", "yes")


def share_out(names: list[str], ask) -> bool:
    """An account that everybody could use, from before there were voice profiles: give it to one person. True if that was done."""
    if not google.TOKEN_FILE.exists() or any(map(connected, names)):
        return False
    try:
        old = google.load_sign_in(google.TOKEN_FILE)
        address = address_of(google._token(google.GMAIL if google.GMAIL in old["scopes"] else google.CALENDAR), old["scopes"])
    except (google.NotConnected, OSError):
        return False
    print(f"\n{address or 'One account'} is connected already, for everybody. Whose is it? From then on it is only for their voice.")
    person = choose(names, ask)
    if not agreed(ask, f"Connect {address or 'it'} to {person}?"):
        sys.exit("Nothing was changed.")
    google.save_sign_in({**old, "address": address}, person)
    google.TOKEN_FILE.unlink()
    print(f"Done. It is now {person}'s. To connect someone else's account, run Connect Google again.")
    return True


def works(scope: str, granted: list) -> str:
    """Try it for real. Shows nothing of what is in there."""
    if scope not in granted:
        return "no, its box was not ticked. Run Connect Google again and tick both"
    answer = google.check_email() if scope == google.GMAIL else google.get_calendar()
    failed = answer == google.NOT_CONNECTED or answer.startswith(("Google refused", "Google had", "I can't reach"))
    return f"signed in, but reading failed. {answer} Check that both APIs are switched on for the project" if failed else "works"


def main(ask=input) -> None:
    details, names, person = client(), people(), ""
    if not details:
        print(STEPS)
        return
    if names:
        if share_out(names, ask):
            return
        print("\nWhose Google account do you want to connect? They need a voice profile first: say \"set up my voice profile\" to an Echo.")
        person = choose(names, ask)
        print(f"\nSign in with {person}'s own Google account. If the browser shows another one, choose Use another account.")
    print(NOTICE)
    if not agreed(ask, "Do you want to connect it?"):
        print("Nothing was changed.")
        return
    print("\nYour browser will open Google's sign-in page.")
    print("Google will warn that it hasn't verified the app. That is normal, because it's your own: choose Advanced, then Go to it.")
    print("Tick both boxes, so it can read your email and your calendar.")
    result = sign_in(details)
    address = address_of(result.pop("access_token"), result["scopes"])
    if person:
        if address and (other := next((n for n in names if n != person and connected(n) == address), None)):
            print(f"\nCareful: {address} is already connected to {other}.")
        if not agreed(ask, f"\nConnect {address or 'this account'} to {person}? Only {person}'s voice will be able to ask about it."):
            print("Nothing was saved. Run Connect Google to try again.")
            return
    google.save_sign_in({**result, "address": address}, person)
    google.asked_by(person, page=not person)
    print("\nConnected. This is read-only: the agent can't send, delete or change anything.")
    for scope, name in ((google.GMAIL, "Gmail"), (google.CALENDAR, "Calendar")):
        print(f"  {name}: {works(scope, result['scopes'])}")
    print("You can use it straight away. Try: \"Do I have any new email?\"")


if __name__ == "__main__":
    main()
