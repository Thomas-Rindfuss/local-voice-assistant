"""Connect the agent to Gmail and Google Calendar, for reading only. Run it with "Connect Google.cmd".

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
from urllib.parse import parse_qs, urlencode, urlparse

import google_tools as google

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
WAIT_S = 300
STEPS = f"""
Google needs a free "app" of your own first. Do this once, signed in to the Google account to read:

 1. Open https://console.cloud.google.com/projectcreate and create a project, e.g. "Home assistant".
 2. Switch on both of these for it:
      https://console.cloud.google.com/apis/library/gmail.googleapis.com
      https://console.cloud.google.com/apis/library/calendar-json.googleapis.com
 3. Open https://console.cloud.google.com/auth/overview and press Get started.
      App name: anything. Audience: External. Email: yours.
 4. On the Audience page, press Publish app. Otherwise Google signs you out every 7 days.
 5. On the Clients page, create a client. Type: Desktop app. Download its JSON file.
 6. Put that file in this folder:
      {google.FOLDER}
 7. Run Connect Google again.
"""


def client() -> dict | None:
    google.FOLDER.mkdir(exist_ok=True)
    files = sorted(google.FOLDER.glob("*.json"), key=lambda f: f.stat().st_mtime)
    if not files:
        return None
    details = json.loads(files[-1].read_text(encoding="utf-8")).get("installed")
    if not details:
        sys.exit("That JSON file isn't for a Desktop app. Create a client of type Desktop app and use its file.")
    return details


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

    server = HTTPServer(("127.0.0.1", 0), Page)
    server.timeout = 1
    redirect = f"http://127.0.0.1:{server.server_port}"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    open_page(AUTH_URL + "?" + urlencode({
        "client_id": details["client_id"], "redirect_uri": redirect, "response_type": "code", "state": state,
        "scope": f"{google.GMAIL} {google.CALENDAR}", "access_type": "offline", "prompt": "consent",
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
    return {"client_id": details["client_id"], "client_secret": details["client_secret"],
            "refresh_token": got["refresh_token"], "scopes": got.get("scope", "").split()}


def main() -> None:
    details = client()
    if not details:
        print(STEPS)
        return
    print("Your browser will open Google's sign-in page.")
    print("Google will warn that it hasn't verified the app. It's your own app: choose Advanced, then Go to it.")
    print("Tick both boxes, so it can read your email and your calendar.")
    result = sign_in(details)
    google.save_sign_in(result)
    print("\nConnected. This is read-only: the agent can't send, delete or change anything.")
    for scope, name in ((google.GMAIL, "Gmail"), (google.CALENDAR, "Calendar")):
        print(f"  {name}: {'yes' if scope in result['scopes'] else 'no, its box was not ticked'}")


if __name__ == "__main__":
    main()
