"""Sets up the sending program (sender.py). Run it with "Set up sending.cmd", and again for a new phone or a new version.

    "Set up sending.cmd" remove     takes it away again, with Google's permission
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "voice"), str(HERE.parent / "agent"), str(HERE.parent)]

NOT_COPIED = shutil.ignore_patterns("site-packages", "__pycache__", "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "*.pdb", "_tkinter*", "tcl*.dll", "tk*.dll", "_test*")
STEPS = """
Sending needs one more OAuth 2.0 Client ID from https://console.cloud.google.com, because the one for reading email only works on this PC.

 1. Open https://console.cloud.google.com/auth/clients in the project that you made for the assistant. Press Create client.
      Application type: Web application. Name: anything, such as Sending.
      Leave "Use this client for an AI-powered agent" unticked.
 2. Under Authorized redirect URIs, press Add URI and paste exactly this:
      {redirect}
      Leave Authorized JavaScript origins, the box above it, empty. An address there gives the error "Invalid Origin".
 3. Press Create, then Download JSON BEFORE you press OK. The secret can't be seen again after that.
      Leave the file in your Downloads folder, and keep it to yourself.
 4. Run Set up sending again.
"""


def address_here() -> str:
    """The phone app's address, from Tailscale."""
    from phone import TAILSCALE
    try:
        found = subprocess.run([str(TAILSCALE), "status", "--json"], capture_output=True, timeout=10)
        name = str((json.loads(found.stdout).get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    except (OSError, ValueError, subprocess.SubprocessError):
        name = ""
    return f"https://{name}" if name.endswith(".ts.net") else ""


def ready() -> dict:
    """Everyone with a Google account and a phone with Face ID set up: their sign-in and the phones' keys."""
    import google_tools as google
    import home_agent
    from history import key_of
    from windows_crypt import unprotect
    try:
        links = json.loads(unprotect((home_agent.DATA / "phone.bin").read_bytes()))["links"]
    except (OSError, ValueError, KeyError):
        return {}
    files, found = {key_of(p): google.file_of(p) for p in google.people()}, {}
    for key, link in links.items():
        file = files.get(key) or google.TOKEN_FILE  # one account for everybody
        if link.get("passkeys") and file.exists():
            found[key] = (file, link["passkeys"])
    return found


def everyone() -> dict:
    """Whose emails, from which address, and with which phones."""
    from mailbox import Mailbox, SignIn
    found = {}
    for key, (file, passkeys) in ready().items():
        try:
            address = Mailbox(file).me()
        except (SignIn, OSError, ValueError):
            address = ""
        if not address:  # leaving them out would take their permission away
            raise SystemExit("The assistant can't reach the email of everybody who has Face ID set up. Check the internet, or run Connect Google.cmd again. Nothing was changed.")
        found[key] = {"address": address, "passkeys": [{k: p[k] for k in ("id", "key")} for p in passkeys]}
    return found


def client_file(redirect: str, folder: Path) -> tuple:
    """The newest file from Google that is for this, and what is wrong if there is none."""
    wrong = ""
    for file in sorted(folder.glob("client_secret*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            web = json.loads(file.read_text("utf-8")).get("web")
        except (OSError, ValueError, AttributeError):
            continue
        if web and redirect in web.get("redirect_uris", []) and web.get("client_secret"):
            return file, ""
        if web:
            wrong = wrong or f"{file.name} is a web client, but without this redirect address: {redirect}"
    return None, wrong


def settings(address: str, people: dict) -> dict:
    return {"origin": address, "others": True, "people": people}


def stage(to: Path, config: dict, client: Path | None) -> None:
    """Everything that gets installed. A Python of its own, because the assistant could change the usual one."""
    base, packages, app = Path(sys.base_prefix), Path(sys.prefix) / "Lib" / "site-packages", to / "program" / "app"
    python = to / "program" / "python"
    python.mkdir(parents=True)
    for file in [base / "python.exe", *base.glob("python3*.dll"), *base.glob("vcruntime*.dll")]:
        shutil.copy2(file, python)
    for folder in ("DLLs", "Lib"):
        shutil.copytree(base / folder, python / folder, ignore=NOT_COPIED)
    (app / "lib").mkdir(parents=True)
    for folder in ("cryptography", "cffi", "pycparser"):
        shutil.copytree(packages / folder, app / "lib" / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for file in packages.glob("_cffi_backend*.pyd"):
        shutil.copy2(file, app / "lib")
    shutil.copy2(HERE / "sender.py", app)
    shutil.copy2(HERE.parent / "voice" / "passkey.py", app)
    data = to / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps(config, indent=1), "utf-8")
    if client:
        shutil.copy2(client, data / "client.json")


def as_administrator(*words) -> bool:
    """Windows asks first."""
    quoted = lambda text: "'" + str(text).replace("'", "''") + "'"
    line = " ".join(f'"{w}"' if " " in str(w) else str(w) for w in ("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", HERE / "install.ps1", *words))
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"$ErrorActionPreference='Stop'; $p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList {quoted(line)}; exit $p.ExitCode"])
    return done.returncode == 0


def install(address: str, people: dict, file: Path | None) -> bool:
    """Asks Windows, installs it, and looks whether the new version answers."""
    import sending
    with tempfile.TemporaryDirectory() as folder:
        stage(Path(folder), settings(address, people), file)
        done = as_administrator("-From", folder)
    now = sending.status(next(iter(people)))
    return bool(done and now and now["others"])


def explain(people: dict) -> None:
    print("\nThis sets up the program that sends emails. It sends only what was approved with Face ID on one of these phones:\n")
    for one in people.values():
        count = len(one["passkeys"])
        print(f"  {count} phone{'s' if count > 1 else ''} can approve emails from {one['address']}")
    print("\nIs that how many of your phones have Face ID set up here? If it is more than that, answer n.")
    print("It can write to any address. Each email needs your approval on the phone.")
    print("Windows will ask for permission once, because the program gets a place where the assistant can't change it.")


def main() -> None:
    import sending
    if "remove" in sys.argv[1:]:
        if sending.PROGRAM.with_name(sending.PROGRAM.name + " before").exists():
            print("Careful: an older one was put aside by \"Set up.cmd\" start over. This deletes that one as well, so \"go back\" can't bring it back.")
        if input("Remove the sending program and its permission from this PC? (y/n) ").strip().lower() == "y":
            print("Done. Google still lists the permission at https://myaccount.google.com/connections, but nothing here can use it any more. If you remove it there, you may have to run Connect Google.cmd again for reading." if as_administrator("-Remove") else "It wasn't removed.")
        return
    address = address_here()
    if not address:
        return print("Tailscale isn't on, or has no address yet. Set up the phone app first: Settings > Phone app on the assistant's page.")
    people = everyone()
    if not people:
        return print("Nobody with a connected Google account has Face ID set up yet. In the phone app, press the button at the top right, then Set up Face ID for emails. Then run this again.")
    there = sending.PROGRAM.exists()
    import google_tools as google
    from set_up import DOWNLOADS
    file, wrong = client_file(f"{address}/allowed", DOWNLOADS)
    own = None if file else client_file(f"{address}/allowed", google.FOLDER)[0]  # the one that reading uses can be good for both
    file = file or own
    if not file and not there:
        print(wrong)
        return print(STEPS.format(redirect=f"{address}/allowed"))
    explain(people)
    if input("\nSet it up? (y/n) ").strip().lower() != "y":
        return print("Nothing was changed.")
    if not install(address, people, file):
        return print("\nThe new version isn't running. Run this again, and look at what the other window says.")
    print("\nDone. Ask for an email in the phone app, and tap Send it. If Google hasn't allowed sending yet, it asks you there.")
    if file and not own and input(f"\n{file.name} in your Downloads folder holds a secret and isn't needed any more. Delete it? (y/n) ").strip().lower() == "y":
        file.unlink()


if __name__ == "__main__":
    main()
