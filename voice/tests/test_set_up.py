"""The guided setup with a made-up Google, Tailscale and phone. Nothing is installed or opened.

    python tests/test_set_up.py
"""

import json
import sys
import tempfile
from pathlib import Path

import test_phone as p  # points all data to a temporary folder
from test_admin import report

import google_tools as google
import home_agent
import phone
import sending
import test_admin as t
from history import key_of
from windows_crypt import protect

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import set_up as s

TEMP = Path(tempfile.mkdtemp())
SHARED = f"https://{p.HOST}/allowed"


def world():
    """A PC on which nothing is set up. Each thing that somebody would do is a function."""
    now = {"running": False, "tailscale": (dict(installed=True, on=False, shared=False, public=False, other=False), ""), "status": None, "opened": [], "ran": []}
    google.FOLDER, home_agent.DATA = Path(tempfile.mkdtemp(dir=TEMP)), Path(tempfile.mkdtemp(dir=TEMP))
    google.TOKEN_FILE, s.DOWNLOADS, s.ASIDE = google.FOLDER / "token.bin", Path(tempfile.mkdtemp(dir=TEMP)), home_agent.DATA / "aside"
    sending.PROGRAM, s.SENDER_DATA = TEMP / google.FOLDER.name / "program", TEMP / google.FOLDER.name / "data"
    s.running, phone.tailscale_now = lambda: now["running"], lambda *a: now["tailscale"]
    sending.status = lambda who: now["status"]
    s.setup.everyone = lambda: {"home": {"address": p.ME, "passkeys": [{"id": "one", "key": "k"}]}}

    def installed(address, people, file):
        now["installed"] = (address, file and file.name)
        sending.PROGRAM.mkdir(parents=True)
        now["status"] = {"others": True, "phones": ["one"], "allowed": False}
        return True
    s.setup.install = installed
    s.connect_google.main = lambda ask: google.TOKEN_FILE.write_bytes(b"made-up")
    return now


def linked(**more):
    (home_agent.DATA / "phone.bin").write_bytes(protect(json.dumps({"links": {"home": {"phones": [], **more}}}).encode()))


def client(folder, name="client_secret_1.json", to=(s.connect_google.LOCAL, SHARED), kind="web"):
    (folder / name).write_text(json.dumps({kind: {"client_id": "id", "client_secret": "made-up", "redirect_uris": list(to)}}))


def guide(now, *doing):
    """Answers each question with the next one: text, or something that they do before they press Enter."""
    doing, asked = iter(doing), []

    def ask(question):
        asked.append(question)
        what = next(doing)
        if callable(what):
            what()
            return ""
        return what
    one = s.Guide(ask, now["opened"].append, lambda words: (now["ran"].append(words[1:]), now.update(tailscale=(dict(installed=True, on=True, shared=True, public=False, other=False), p.HOST))))
    try:
        one.go()
        return "all", asked
    except s.Stop:
        return "stopped", asked


def all_of_it():
    now = world()
    on = lambda: now.update(tailscale=(dict(installed=True, on=True, shared=False, public=False, other=False), p.HOST))
    end, asked = guide(now, "", "", lambda: now.update(running=True), on, "y", "", linked, "n", "", "", "", "", "", lambda: client(s.DOWNLOADS, to=[SHARED]), lambda: client(s.DOWNLOADS),
                       lambda: linked(passkeys=[{"id": "one"}]), "y", lambda: now["status"].update(allowed=True))
    report("somebody new gets through all of it", end == "all" and all(check() for _, check, _ in s.Guide().steps()), (end, asked[-1:]))
    report("Tailscale shares only the phone app, and not with everyone", now["ran"] == [["serve", "--bg", "8095"]], now["ran"])
    report("one client for both, and it isn't left in Downloads", now["installed"] == (f"https://{p.HOST}", "client_secret_1.json") and not list(s.DOWNLOADS.iterdir()) and s.our_client().parent == google.FOLDER)
    report("the reading sign-in can use that client", s.connect_google.client()["redirect"] == s.connect_google.LOCAL)
    end, asked = guide(now)
    report("when all is done it asks nothing", end == "all" and not asked)

    linked(passkeys=[{"id": "one"}, {"id": "two"}])
    now["status"]["phones"] = ["one"]
    report("a new phone needs the sending program to know it", [name for name, check, _ in s.Guide().steps() if not check()] == ["The sending program is installed"])
    linked(passkeys=[{"id": "one"}])


def in_the_middle():
    now = world()
    now.update(running=True, tailscale=(dict(installed=True, on=True, shared=True, public=False, other=False), p.HOST))
    linked()
    report("it can be stopped", guide(now, "", "y", "s")[0] == "stopped")
    client(s.DOWNLOADS)
    end, asked = guide(now, "", "y", "", "s")
    report("and goes on where it was", end == "stopped" and google.TOKEN_FILE.exists() and s.our_client() and len(asked) == 4, asked)
    now = world()
    now.update(running=True, tailscale=(dict(installed=True, on=True, shared=True, public=False, other=False), p.HOST), status={"others": True, "phones": ["one"], "allowed": True})
    linked(passkeys=[{"id": "one"}])
    client(google.FOLDER, kind="installed")
    google.TOKEN_FILE.write_bytes(b"made-up")
    sending.PROGRAM.mkdir(parents=True)
    report("somebody who set it up with two clients needs nothing", guide(now) == ("all", []))


def over_and_back():
    now = world()
    linked(passkeys=[{"id": "one"}])
    client(google.FOLDER)
    google.TOKEN_FILE.write_bytes(b"old")
    (home_agent.DATA / "tasks.bin").write_bytes(b"tasks")
    sending.PROGRAM.mkdir(parents=True)
    calls, before = [], {n: f.read_bytes() for n, f in s.places().items()}

    def install(what, good=True):
        calls.append(what)
        if good:
            there = Path(f"{sending.PROGRAM} before")
            if what == "-Aside":
                sending.PROGRAM.rename(there)
            elif what == "-Back":
                there.rename(sending.PROGRAM)
        return good
    yes, kept = (lambda question: "y"), lambda: {n: f.read_bytes() for n, f in s.places().items()} == before and not s.ASIDE.exists()
    now["running"] = True
    report("not while the assistant runs", "Stop the assistant" in s.start_over(yes, install) and kept() and not calls)
    now["running"] = False
    report("no changes nothing", "Nothing" in s.start_over(lambda q: "n", install) and kept() and not calls)
    report("nor does a no to Windows", "left as they are" in s.start_over(yes, lambda what: install(what, False)) and kept())
    s.start_over(yes, install)
    report("after starting over nothing is set up, and the tasks are still there", not s.places() and not s.links() and not s.reading() and (home_agent.DATA / "tasks.bin").exists() and not sending.PROGRAM.exists())
    report("it isn't put aside twice", "already" in s.start_over(yes, install))
    google.TOKEN_FILE.write_bytes(b"new")
    s.go_back(yes, install)
    report("going back brings all of it back", kept() and sending.PROGRAM.exists() and calls[-1] == "-Back", calls)
    s.start_over(yes, install)
    google.TOKEN_FILE.write_bytes(b"new")
    s.keep_new(yes, install)
    report("keeping the new one deletes the old one", not s.ASIDE.exists() and google.TOKEN_FILE.read_bytes() == b"new" and calls[-1] == "-Forget")


def interrupted():
    """Stopped at every single file, and run again. No old sign-in may be lost, and nothing new may stay."""
    real, yes, old = s.move, (lambda q: "y"), {"google/client_secret_1.json", "google/person-a.bin", "google/token.bin", "phone.bin"}
    lost, left, runs = [], [], 0

    def prepare():
        world()
        linked(passkeys=[{"id": "old"}])
        client(google.FOLDER)
        google.TOKEN_FILE.write_bytes(b"old")
        (google.FOLDER / "person-a.bin").write_bytes(b"old")
        return {n: f.read_bytes() for n, f in s.places().items()}

    def breaking(at):
        count = iter(range(99))

        def one(file, to):
            if next(count) == at:
                raise PermissionError(13, "in use", str(file))
            real(file, to)
        return one

    def go(work, at):
        s.move = breaking(at)
        try:
            work(yes, lambda what: True)
            return False
        except PermissionError:
            return True
        finally:
            s.move = real
    for at in range(4):
        kept = prepare()
        assert set(kept) == old and go(s.start_over, at)
        lost += [] if "start over" in s.keep_new(yes) else ["keep new ran"]
        s.go_back(yes)
        lost += [] if {n: f.read_bytes() for n, f in s.places().items()} == kept and not s.ASIDE.exists() else [("start over, then back", at)]
        kept = prepare()
        go(s.start_over, at)
        s.start_over(yes)
        left += [("start over twice", at)] if s.places() else []
        s.go_back(yes)
        lost += [] if {n: f.read_bytes() for n, f in s.places().items()} == kept else [("start over twice, then back", at)]
    for at in range(20):
        kept = prepare()
        s.start_over(yes)
        linked(passkeys=[{"id": "new"}])
        google.TOKEN_FILE.write_bytes(b"new")
        (google.FOLDER / "person-b.bin").write_bytes(b"new")
        if not go(s.go_back, at):
            break
        runs += 1
        s.go_back(yes)
        lost += [] if {n: f.read_bytes() for n, f in s.places().items()} == kept and not s.ASIDE.exists() else [("back twice", at)]
    for damage in (b"", None):
        kept = prepare()
        s.start_over(yes)
        (s.ASIDE / "state.json").unlink() if damage is None else (s.ASIDE / "state.json").write_bytes(damage)
        linked(passkeys=[{"id": "new"}])
        again = s.start_over(yes)
        s.go_back(yes)
        lost += [] if "already" in again and {n: f.read_bytes() for n, f in s.places().items()} == kept else [("damaged notes", damage)]
    report("no old sign-in is lost, wherever it is interrupted", not lost and runs == 7, (lost, runs))
    report("and starting over can be finished", not left, left)


def more_people():
    now = world()
    calls = []
    s.start_over(lambda q: "y", lambda what: calls.append(what) or True)
    sending.PROGRAM.mkdir(parents=True)
    s.go_back(lambda q: "y", lambda what: calls.append(what) or True)
    report("going back takes away a sending program that is new", calls == ["-Remove"], calls)

    real = google.people
    google.people = lambda: ["Ann"]
    (google.FOLDER / "x").write_bytes(b"")
    file_of, google.file_of = google.file_of, lambda person: google.FOLDER / "x"
    (home_agent.DATA / "phone.bin").write_bytes(protect(json.dumps({"links": {key_of("Ann"): {"passkeys": [{"id": "one"}]}, "bob": {"passkeys": [{"id": "two"}]}}}).encode()))
    now["status"] = {"others": True, "phones": ["one"], "allowed": True}
    report("somebody without a Google account doesn't hold it up", s.knows_phones())
    now["status"]["phones"] = ["one", "lost"]
    report("a phone that isn't linked any more has to go", not s.knows_phones())
    google.people, google.file_of = real, file_of


if __name__ == "__main__":
    all_of_it()
    in_the_middle()
    over_and_back()
    interrupted()
    more_people()
    print(f"{t.failures} failed")
    import shutil
    shutil.rmtree(TEMP, ignore_errors=True)
    sys.exit(bool(t.failures))
