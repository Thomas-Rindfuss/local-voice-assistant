"""One guided setup for everything that needs a permission. Run it with "Set up.cmd".

It looks at what is done already and goes on from there, so it can be stopped and started again at any time.

    "Set up.cmd" start over     puts the sign-ins, the linked phones and the sending program aside, to begin again like somebody new
    "Set up.cmd" go back        brings them back
    "Set up.cmd" keep new       deletes what was put aside
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import webbrowser
import winreg
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "voice"), str(HERE / "agent"), str(HERE / "sender")]

_screen = os.dup(2)
with open(os.devnull, "w") as nowhere:  # the speech programs that come along tell about the graphics card
    os.dup2(nowhere.fileno(), 2)
try:
    import connect_google
    import google_tools as google
    import home_agent
    import phone
    import sending
    import setup
    from windows_crypt import unprotect
finally:
    os.dup2(_screen, 2)
    os.close(_screen)

PAGE = "http://localhost:8090"
ASIDE = home_agent.DATA / "before starting over"
SENDER_DATA = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / sending.PROGRAM.name


def downloads() -> Path:
    """Windows lets people move it."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            return Path(os.path.expandvars(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0]))
    except OSError:
        return Path.home() / "Downloads"


DOWNLOADS = downloads()


class Stop(Exception):
    """They want to go on another time."""


# ---- what there is ----

def running() -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", 8090)) == 0


def links() -> dict:
    try:
        return json.loads(unprotect((home_agent.DATA / "phone.bin").read_bytes()))["links"]
    except (OSError, ValueError, KeyError):
        return {}


def address() -> str:
    found, name = phone.tailscale_now()
    return f"https://{name}" if found["on"] and found["shared"] and name else ""


def reading() -> bool:
    return google.TOKEN_FILE.exists() or bool(google.people())


def redirects() -> list[str]:
    there = address()
    return [connect_google.LOCAL] + ([f"{there}/allowed"] if there else [])


def our_client(folder: Path | None = None) -> Path | None:
    """Google's file for the one client that is used for everything."""
    for file in sorted((folder or google.FOLDER).glob("client_secret*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            web = json.loads(file.read_text("utf-8")).get("web") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if web.get("client_secret") and set(redirects()) <= set(web.get("redirect_uris", [])):
            return file
    return None


def allowed() -> bool:
    return any((sending.status(key) or {}).get("allowed") for key in links())


def knows_phones() -> bool:
    """The sending program is there, and knows exactly the phones that can approve now."""
    faces = {key: {p["id"] for p in passkeys} for key, (_, passkeys) in setup.ready().items()}
    if not faces or not sending.PROGRAM.exists():
        return False
    for key, ids in faces.items():
        found = sending.status(key)
        if not found or not found["others"] or ids != set(found["phones"]):
            return False
    return True


# ---- the steps ----

class Guide:
    def __init__(self, ask=input, show=webbrowser.open, run=subprocess.run):
        self.ask, self.show, self.run = ask, show, run

    def wait(self, text="When that is done, come back to this window and press Enter"):
        if self.ask(f"{text}, or type s to stop: ").strip().lower() in ("s", "stop"):
            raise Stop

    def yes(self, question: str) -> bool:
        return self.ask(f"{question} (y/n) ").strip().lower() in ("y", "yes")

    def until(self, done, again: str, text="When that is done, come back to this window and press Enter"):
        while True:
            self.wait(text)
            if done():
                return
            print(f"\n  {again}")

    def steps(self) -> list:
        return [("The assistant is running", running, self.start), ("Tailscale shares the phone app", lambda: bool(address()), self.tailscale), ("A phone is linked", lambda: bool(links()), self.link),
                ("An OAuth 2.0 Client ID is made on Google's website (console.cloud.google.com)", lambda: bool(our_client()) or reading() and sending.PROGRAM.exists(), self.client), ("The assistant can read your email and calendar", reading, self.read),
                ("Face ID is set up on the phone", lambda: bool(setup.ready()), self.face), ("The sending program is installed", knows_phones, self.install),
                ("Google allows sending", allowed, self.allow)]

    def go(self):
        if (step := aside().get("step")) and step != "aside":
            print(f"\n{UNFINISHED[step]}")
            raise Stop
        steps = self.steps()
        done = [check() for _, check, _ in steps]
        print("\nThis sets up the phone app, your email and calendar, and sending emails that you approve.\nIt takes about 20 minutes the first time. You can stop at any time and go on later.\n")
        for (name, _, _), there in zip(steps, done):
            print(f"  [{'x' if there else ' '}] {name}")
        if all(done):
            return print("\nEverything is set up. For another person's email, run Connect Google.cmd. For a new phone, link it on the Settings page, set up Face ID there, and run this again.")
        self.wait("\nPress Enter to begin" if not any(done) else "\nPress Enter to go on with what is missing")
        for number, (name, check, work) in enumerate(steps, 1):
            if check():
                continue
            print(f"\n---- Step {number} of {len(steps)}: {name} ----\n")
            work()
            if not check():
                print("\nThis step isn't finished yet. Run Set up again to go on from here.")
                raise Stop
            print("\n  Done.")
        print("\nEverything is set up. Try \"do I have any new email?\" in the phone app.")

    def start(self):
        print("Start the model with Start Muse Glimmer.cmd and wait until it says that it is listening.\nThen start voice\\Start Voice.cmd. Leave both windows open.")
        self.until(running, "The assistant doesn't answer yet. That can take a minute.")

    def tailscale(self):
        look = lambda: phone.tailscale_now()[0]
        if not look()["on"]:
            print("Tailscale connects your phone with this PC, also away from home. A personal account is free.\n\n 1. Install it on this PC and sign in: https://tailscale.com/download\n 2. Install it on your phone from its app store, and sign in to the same account.\n\n"
                  "This PC's name in Tailscale becomes public, so choose one that says nothing about you.\n")
            self.show("https://tailscale.com/download")
            self.until(lambda: look()["on"], "Tailscale isn't on yet. Look for its icon next to the clock.")
        if address():
            return
        print("Now Tailscale has to share the phone app with your own devices. Nobody else can open it.\nThe first time, it shows a web address below. Open it and allow HTTPS there. Leave Funnel off.\n")
        if look()["other"]:
            print("Careful: this PC already shares something else there with Tailscale. Sharing the phone app can replace it.\n")
        if not self.yes("Share it?"):
            raise Stop
        self.run([str(phone.TAILSCALE), "serve", "--bg", str(phone.PORT)])

    def link(self):
        print("The Settings page opens now. Under Phone app, press Link a phone, and scan the code with your phone's camera.\n\n"
              "On an iPhone, then tap Share in Safari and Add to Home Screen. Open the app from there and press Allow alerts.\nIf that button isn't there, close the app completely and open it again.\n\nThe next step is here on the PC.\n")
        self.show(PAGE + "/#settings")
        self.until(lambda: bool(links()), "No phone is linked yet.")

    def client(self):
        """One OAuth client for reading and for sending. The permissions stay apart: the sending one goes only to the sending program."""
        print("You do this step on this PC, on Google's website for developers: https://console.cloud.google.com\nThere you make an OAuth 2.0 Client ID. It lets the assistant ask Google for access to your email and calendar.\nIt is free, you make it once, and everybody in your home can use it. Nothing has to be installed.\n\n"
              "The pages open by themselves, one after the other. After each one, come back to this window.\nIf Google offers a free trial or asks for a card, you can skip that.\n\nIf you use several Google accounts, choose the same one on each page.\nIf you have made client IDs before, you can leave them as they are.")
        if not self.yes("\nDo you already have a project for the assistant on console.cloud.google.com?"):
            for title, url, text in (
                    ("Create a project", "https://console.cloud.google.com/projectcreate", "Give it any name, such as Home, and press Create.\nOn each page after this, check that its name is shown at the top."),
                    ("Switch on the Gmail API", "https://console.cloud.google.com/apis/library/gmail.googleapis.com", "Press Enable."),
                    ("Switch on the Google Calendar API", "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com", "Press Enable."),
                    ("Fill in the consent screen", "https://console.cloud.google.com/auth/overview", "Google calls your project an app here. Press Get started. App name: anything. Audience: External. Email: yours.\nNo Get started button? Then it is done already."),
                    ("Publish it", "https://console.cloud.google.com/auth/audience", "If the status is Testing, press Publish app. Otherwise Google signs you out every 7 days.\nYou don't need to have it verified for your own use.")):
                print(f"\n{title}: {url}\n{text}\n")
                self.show(url)
                self.wait()
        url = "https://console.cloud.google.com/auth/clients"
        print(f"\nCreate the OAuth 2.0 Client ID: {url}\n\n 1. Press Create client. Application type: Web application. Name: anything.\n    Leave \"Use this client for an AI-powered agent\" unticked.\n"
              " 2. Under Authorized redirect URIs, add exactly these:\n\n" + "\n".join(f"      {r}" for r in redirects()) + "\n\n    Each one goes in a field of its own: press Add URI for the next one.\n    Leave Authorized JavaScript origins, the box above it, empty.\n    \"Invalid Origin: URIs must not contain a path\"? Then an address is in that box. Move it down to Authorized redirect URIs.\n\n 3. Press Create, then Download JSON BEFORE you press OK. The secret can't be seen again after that.\n"
              "    Leave the file in your Downloads folder, and don't send it to anybody.\n")
        self.show(url)
        google.FOLDER.mkdir(parents=True, exist_ok=True)
        self.until(lambda: bool(our_client(DOWNLOADS) or our_client()), "There is no file in your Downloads folder yet that has these addresses in it. Check them at Google.\n  Is the file somewhere else? Then move it to Downloads, or to agent\\google in the assistant's folder.\n  If you have to change them there, add a new secret to the client, and download the file again.")
        if file := our_client(DOWNLOADS):
            shutil.move(file, google.FOLDER / file.name)
            print("\n  The file was moved from your Downloads folder to agent\\google.")

    def read(self):
        print("Google's page asks only for reading here. That is right: the permission to send comes in the last step, on your phone.\nIt goes only to the program that checks your approval, so the assistant itself can't send.")
        connect_google.main(self.ask)

    def face(self):
        print("You approve each email with Face ID or your fingerprint. In the phone app, press the button at the top right,\nthen Set up Face ID for emails. The phone calls it a passkey.\n")
        self.until(lambda: bool(setup.ready()), "No phone has set it up yet. If you don't see the button, close the app and open it again.\n  If a phone has it already, that person's Google account isn't connected: run Connect Google.cmd for them.")

    def install(self):
        people, there = setup.everyone(), address()
        if not people or not there:
            return
        setup.explain(people)
        if not self.yes("\nInstall it?"):
            raise Stop
        file = our_client()
        if not file and not sending.PROGRAM.exists():
            return print("\nGoogle's file isn't in agent\\google any more. Run Set up sending.cmd, which shows how to make a new one.")
        if not setup.install(there, people, file):
            print("\nIt isn't running. Look at what the other window said.")

    def allow(self):
        print("The last step is on your phone:\n\n 1. In the app's chat, type: email me that the setup works\n 2. Check the email and tap Send it, then Go to Google. Allow sending there. If Google says that the app isn't verified, choose Advanced, then Go to it.\n 3. Back in the app, tap Send it once more.\n")
        self.until(allowed, "Google hasn't allowed it yet.")


# ---- starting over, with a way back ----
# Each of these can be interrupted and run again. Nothing that was signed in before is deleted until somebody asks for that.

UNFINISHED = {"putting": "\"start over\" isn't finished. Run \"Set up.cmd\" start over again, or \"Set up.cmd\" go back.", "back": "\"go back\" isn't finished. Run \"Set up.cmd\" go back again.",
              "deleting": "\"keep new\" isn't finished. Run \"Set up.cmd\" keep new again."}
STOP_IT = "Stop the assistant first: close the window of Start Voice. Then run this again."


def places() -> dict[str, Path]:
    """What goes aside: who signed in, and which phones are linked. Tasks, chats and settings stay."""
    return {**{f"google/{f.name}": f for f in google.FOLDER.glob("*") if f.is_file()}, **({"phone.bin": f} if (f := home_agent.DATA / "phone.bin").is_file() else {})}


def home_of(name: str) -> Path:
    return google.FOLDER / name.removeprefix("google/") if name.startswith("google/") else home_agent.DATA / name


def aside() -> dict:
    """How far it is. step: putting, aside, back or deleting. files: what belongs to the old setup. sender: whether it had the sending program."""
    try:
        return json.loads((ASIDE / "state.json").read_text("utf-8"))
    except FileNotFoundError:
        if not (ASIDE / "old").exists():
            return {}
    except ValueError:
        pass
    return {"step": "aside", "files": [], "sender": True, "damaged": True}  # its notes are gone, and what was put aside is still there


def note(**state):
    ASIDE.mkdir(parents=True, exist_ok=True)
    with (ASIDE / "state.new").open("w", encoding="utf-8") as f:
        f.write(json.dumps(state))
        f.flush()
        os.fsync(f.fileno())
    os.replace(ASIDE / "state.new", ASIDE / "state.json")


def move(file: Path, to: Path):
    """Never over another file."""
    to.parent.mkdir(parents=True, exist_ok=True)
    while to.exists():
        to = to.with_name("_" + to.name)
    file.rename(to)


def before(folder: Path) -> Path:
    return folder.with_name(folder.name + " before")


def sender_aside() -> bool:
    return before(sending.PROGRAM).exists() or before(SENDER_DATA).exists()


def sender_here() -> bool:
    return sending.PROGRAM.exists() or SENDER_DATA.exists()


def forget_aside():
    for folder in (ASIDE / "replaced", ASIDE / "old"):
        if folder.exists():
            shutil.rmtree(folder)
    (ASIDE / "state.json").unlink()  # only when all of it is gone
    shutil.rmtree(ASIDE, ignore_errors=True)


def start_over(ask=input, install=setup.as_administrator) -> str:
    now = aside()
    if now and now["step"] != "putting":
        return UNFINISHED.get(now["step"], "There is a setup put aside already. Use \"go back\" or \"keep new\" first.")
    if running():
        return STOP_IT
    print("This puts your Google sign-ins, the linked phones and the sending program aside, so that you can set everything up like somebody new.\nYour tasks, chats and settings stay. \"Set up.cmd\" go back brings everything back.")
    if ask("Start over? (y/n) ").strip().lower() != "y":
        return "Nothing was changed."
    if not now:
        now = {"step": "putting", "files": list(places()), "sender": sender_here()}
        note(**now)
    if now["sender"] and sender_here() and not install("-Aside"):
        if not sender_aside() and not (ASIDE / "old").exists():
            forget_aside()
        return "The sending program couldn't be put aside. Your sign-ins and phones were left as they are. Look at what the other window said, and then run this again."
    for name, file in places().items():
        if name in now["files"] and not (ASIDE / "old" / name).exists():
            move(file, ASIDE / "old" / name)
    note(**{**now, "step": "aside"})
    return "Done. Start the assistant again, and then run Set up.cmd."


def go_back(ask=input, install=setup.as_administrator) -> str:
    now = aside()
    if not now:
        return "There is nothing put aside."
    if now["step"] == "deleting":
        return UNFINISHED["deleting"]
    if running():
        return STOP_IT
    if ask("Bring the old setup back? What you set up since then is deleted. (y/n) ").strip().lower() != "y":
        return "Nothing was changed."
    old = {f.relative_to(ASIDE / "old").as_posix() for f in (ASIDE / "old").rglob("*") if f.is_file()}
    if now.get("damaged"):  # what was put aside comes back, and nothing else is deleted
        now = {"step": "aside", "files": sorted(old | places().keys()), "sender": True}
    change = "-Back" if sender_aside() else "-Remove" if sender_here() and not now["sender"] else ""  # one that was installed since goes
    note(**{**now, "step": "back"})
    if change and not install(change):
        return "The sending program couldn't be changed back. Your sign-ins and phones weren't touched by this. Look at what the other window said, and then run this again."
    for name, file in places().items():
        if name not in now["files"] or (ASIDE / "old" / name).exists():  # new since then. The others are old ones that are back already, or never left
            move(file, ASIDE / "replaced" / name)
    for name in sorted(old):
        if (ASIDE / "old" / name).exists():
            move(ASIDE / "old" / name, home_of(name))
    forget_aside()
    return "Done. Start the assistant again."


def keep_new(ask=input, install=setup.as_administrator) -> str:
    now = aside()
    if not now:
        return "There is nothing put aside."
    if now["step"] in ("putting", "back"):
        return UNFINISHED[now["step"]]
    if ask("Delete the old setup that was put aside? It can't be brought back after that. (y/n) ").strip().lower() != "y":
        return "Nothing was changed."
    if sender_aside() and not install("-Forget"):
        return "The old sending program couldn't be deleted. Look at what the other window said, and then run this again."
    note(**{**now, "step": "deleting"})
    forget_aside()
    return "Done."


if __name__ == "__main__":
    what = " ".join(sys.argv[1:]).lower()
    try:
        if what:
            print({"start over": start_over, "go back": go_back, "keep new": keep_new}.get(what, lambda: __doc__)())
        else:
            Guide().go()
    except (Stop, KeyboardInterrupt, EOFError):
        print("\nRun Set up.cmd again to go on.")
    except OSError as x:
        print(f"\nIt couldn't finish: {x.strerror or type(x).__name__}{f' ({Path(x.filename).name})' if x.filename else ''}. Close other programs that use the assistant's files, and run the same thing again. It goes on where it stopped.")
