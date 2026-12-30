"""The task list: the file, the days, finding a task, whose list it is, and the page. Made-up data only.

    python tests/test_tasks.py          without the model
    python tests/test_tasks.py model    how the real model uses it. Needs the model server
"""

import asyncio
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from types import SimpleNamespace

import test_admin as t
from test_admin import call, connect, engines, report

import google_tools
import guard
import home_settings
import task_tools
import tasks
from windows_crypt import unprotect

ME = "alex"
WEDNESDAY = date(2026, 12, 30)


def empty():
    for file in tasks.FOLDER.glob("*/*"):
        file.unlink()
    task_tools.use(ME)


def refused(work, *given, kind=tasks.Refused, **more):
    try:
        work(*given, **more)
    except kind as e:
        return str(e) or True
    return False


def the_file():
    empty()
    a, b = tasks.add(ME, "  water   bill. ", "72 dollars", "2027-01-09"), tasks.add(ME, "Desk repair", state="waiting")
    report("saved, tidied and read again", [x["title"] for x in tasks.load(ME)] == ["Water bill", "Desk repair"] and a["due"] == "2027-01-09" and b["state"] == "waiting", tasks.load(ME))
    raw = (tasks.FOLDER / ME / "tasks.bin").read_bytes()
    report("encrypted on disk", b"ater" not in raw and "Water bill" in unprotect(raw).decode())
    done = tasks.change(ME, a["id"], "done", rev=1)
    report("done, with when and by whom", done["state"] == "done" and done["closed"] and done["rev"] == 2 and done["history"][-1]["what"] == "Done" and done["history"][-1]["by"] == "voice", done)
    report("the same again does no harm", tasks.change(ME, a["id"], "done")["rev"] == 2)
    report("an old view can't change a newer task", "meantime" in str(refused(tasks.change, ME, a["id"], "open", rev=1, kind=tasks.Changed)))
    back = tasks.change(ME, a["id"], "open")
    report("reopened", back["state"] == "open" and back["closed"] is None and back["due"] == "2027-01-09")
    last = tasks.add(ME, "Third")["id"]
    tasks.change(ME, last, "delete")
    report("a number is never used again, also in another list", tasks.add("sam", "Other")["id"] > last)
    (tasks.FOLDER / "next-id.txt").unlink()
    report("not even if the counter is lost", tasks.add(ME, "Fourth")["id"] > max(x["id"] for x in tasks.load("sam")))
    for what, given in {"no title": (" . ",), "a wrong date": ("x", "", "2027-02-30"), "later without a day": ("x", "", None, "later"), "an odd state": ("x", "", None, "gone")}.items():
        report(f"refused: {what}", refused(tasks.add, ME, *given))
    for name in ("..", "a/b", "..\\x", ""):
        report(f"no other folder: {name!r}", refused(tasks.load, name))
    tasks.MOST_OPEN, most = len(tasks.load(ME)), tasks.MOST_OPEN
    report("there is a limit", refused(tasks.add, ME, "One more"))
    tasks.MOST_OPEN = most

    empty()
    later = tasks.add(ME, "Call the electrician", due=None, state="open")
    tasks.change(ME, later["id"], "waiting")
    tasks.change(ME, later["id"], "later", until=str(date.today() + timedelta(days=3)))
    report("later: hidden until that day", tasks.load(ME)[0]["state"] == "later" and tasks.load(ME, date.today() + timedelta(days=2))[0]["state"] == "later")
    now = tasks.load(ME, date.today() + timedelta(days=3))[0]
    report("then back to what it was, and it counts as news", now["state"] == "waiting" and now["look_again"] is None and now["news"] == 1 and now["history"][-1]["by"] == "clock", now)
    report("later needs a day that is still to come", refused(tasks.change, ME, later["id"], "later", until=str(date.today())))
    tasks.change(ME, later["id"], "dropped")
    report("closed ones are kept for a while", tasks.load(ME, date.today() + timedelta(days=80)))
    os.utime(tasks.FOLDER / ME / "tasks.bin", (time.time() + 80 * 86400,) * 2)
    report("and then deleted", not tasks.load(ME, date.today() + timedelta(days=95)))

    empty()
    with ThreadPoolExecutor(8) as pool:
        made = list(pool.map(lambda i: tasks.add(ME, f"Number {i}")["id"], range(24)))
    report("several at the same moment: none is lost, no number twice", len(set(made)) == 24 == len(tasks.load(ME)), made)

    empty()
    tasks.add(ME, "Precious")
    file, copy = tasks.FOLDER / ME / "tasks.bin", tasks.FOLDER / ME / "tasks-backup.bin"
    tasks.add(ME, "Second")
    os.utime(copy, (time.time() - 90000,) * 2)
    tasks.add(ME, "Third one")
    report("the copy is as it was before the first change of the day", [x["title"] for x in tasks._read(copy)] == ["Precious", "Second"])
    file.write_bytes(b"damaged")
    report("a damaged file is never seen as empty", refused(tasks.load, ME, kind=tasks.Unreadable) and refused(tasks.add, ME, "x", kind=tasks.Unreadable) and file.read_bytes() == b"damaged")
    report("the voice says so", "can't be read" in task_tools.see_tasks() and "can't be read" in task_tools.add_task("x"), task_tools.see_tasks())
    tasks.restore(ME)
    report("the copy can be put back, and the damaged file is kept", len(tasks.load(ME)) == 2 and list(file.parent.glob("unreadable-*.bin")))
    report("but not over a good one", refused(tasks.restore, ME) and len(tasks.load(ME)) == 2)
    file.unlink()
    report("a file that has gone isn't an empty list either", refused(tasks.load, ME, kind=tasks.Unreadable) and refused(tasks.add, ME, "x") and ME in tasks.lists())
    swap, tasks._swap = tasks._swap, lambda f, content: (_ for _ in ()).throw(OSError("full")) if f.name == "tasks.bin" else swap(f, content)
    failed = refused(tasks.restore, ME)
    tasks._swap = swap
    report("putting it back fails half way: the copy is still good", failed and refused(tasks.load, ME, kind=tasks.Unreadable) and len(tasks._read(copy)) == 2)
    tasks.restore(ME)
    report("and the next try works", len(tasks.load(ME)) == 2)

    with file.open("rb"):  # Windows then doesn't let it be replaced
        said = task_tools.add_task("While it is locked")
    report("a file that is in use: it says so, and nothing is lost", said.startswith("Nothing changed") and len(tasks.load(ME)) == 2 and "in use" in said, said)
    one = tasks.add(ME, "Sleeping", state="later", until=str(date.today() + timedelta(days=1)))
    with file.open("rb"):
        report("looking still works then, also on the day a task comes back", any(x["title"] == "Sleeping" and x["state"] == "open" for x in tasks.load(ME, date.today() + timedelta(days=1))))
    tasks.change(ME, one["id"], "done")
    report("a clock that is years ahead deletes nothing", len(tasks.load(ME, date(2036, 1, 1))) == 3)

    empty()
    tasks.add(tasks.HOME, "Shared one"), tasks.add(ME, "Mine")
    save, tasks._save = tasks._save, lambda who, items: (_ for _ in ()).throw(tasks.Refused("no")) if who == tasks.HOME else save(who, items)
    refused(tasks.move, tasks.HOME, ME)
    tasks._save = save
    tasks.move(tasks.HOME, ME)
    report("moved again after it stopped half way: nothing twice", sorted(x["title"] for x in tasks.load(ME)) == ["Mine", "Shared one"] and not tasks.load(tasks.HOME), tasks.load(ME))


def days():
    for text, day in {"Friday": "2027-01-01", "by Friday": "2027-01-01", "in two weeks": "2027-01-13", "the 15th": "2027-01-15", "January 4": "2027-01-04", "jan 9th": "2027-01-09", "9 January": "2027-01-09",
                      "the 31st": "2026-12-31", "end of the month": "2026-12-31", "next week": "2027-01-04", "tomorrow": "2026-12-31", "in a month": "2027-01-30", "2027-01-09": "2027-01-09", "february 29": "2028-02-29",
                      "Friday the 8th": "2027-01-08", "Saturday, January 9": "2027-01-09", "this weekend": "2027-01-02", "January 9, 2028": "2028-01-09", "today": "2026-12-30", "ten days": "2027-01-09", "the first of the month": "2027-01-01",
                      "the twenty-first": "2027-01-21", "January third": "2027-01-03", "sometime next week": "2027-01-04", "the first of next month": "2027-01-01", "the 31st of next month": "2027-01-31"}.items():
        try:
            found = str(tasks.day_of(text, WEDNESDAY))
        except ValueError:
            found = "not understood"
        report(f"{text}: {day}", found == day, found)
    report("due next week or next month: by its end", str(tasks.day_of("next week", WEDNESDAY, end=True)) == "2027-01-08" and str(tasks.day_of("next month", WEDNESDAY, end=True)) == "2027-01-31")
    report("on a Friday, next Friday is in a week", str(tasks.day_of("next friday", date(2027, 1, 1))) == "2027-01-08")
    for text in ("a while", "whenever", "", "the 5th of this month", "mayor 5", "Friday, January 9", "the 45th", "February 30", "soon", "13 13"):
        try:
            found = tasks.day_of(text, WEDNESDAY)
        except ValueError:
            found = None
        report(f"asks instead of guessing: {text!r}", found is None, found)


def by_voice():
    empty()
    said = task_tools.add_task("call the electrician", "in three days")
    report("added, and it says the day", said.startswith("Added") and "Call the electrician, due " in said, said)
    report("the same twice stays one", "already" in task_tools.add_task("Call the electrician.") and len(tasks.load(ME)) == 1)
    report("but a new day is written down", "updated" in task_tools.add_task("Call the electrician", "tomorrow") and tasks.load(ME)[0]["due"] == str(date.today() + timedelta(days=1)))
    report("a day it doesn't understand: nothing is saved", "Nothing changed" in task_tools.add_task("Paint the fence", "one of these days") and len(tasks.load(ME)) == 1)
    report("nor one that has passed", "Nothing changed" in task_tools.add_task("Paint the fence", "2020-01-01") and len(tasks.load(ME)) == 1)
    task_tools.add_task("Water bill", "in ten days", "72 dollars")
    task_tools.add_task("Water the plants")
    task_tools.add_task("Desk repair", waiting=True)
    said = task_tools.see_tasks()
    report("the list: what is due first comes first, and what others do apart", said.startswith("You have 4 tasks. To do: Call the electrician, due tomorrow; Water bill") and said.endswith("Waiting for someone else: Desk repair."), said)
    report("only what is due soon", "Water bill" not in task_tools.see_tasks(days=7) and "electrician" in task_tools.see_tasks(days=2))
    report("nothing due today, but others", "Nothing is due today. 4 other" in task_tools.see_tasks(days=1), task_tools.see_tasks(days=1))
    for words, title in {"the water bill": "Water bill", "the electrician": "Call the electrician", "the desk": "Desk repair", "water the plants": "Water the plants", "plants": "Water the plants"}.items():
        found, sure = task_tools.find(tasks.load(ME), words)
        report(f"found by “{words}”", sure and [f["title"] for f in found] == [title], found)
    said = task_tools.change_task("water", "done")
    report("several fit: it asks, and nothing changes", "Ask which" in said and "Water bill" in said and "Water the plants" in said and all(x["state"] != "done" for x in tasks.load(ME)), said)
    for title, near in (("Call the electricity company", "call the electrician now"), ("Book the flight", "the light"), ("Pay Paula", "Paul"), ("Renew insurance for Marian", "Maria insurance")):
        one = tasks.add(ME, title)
        said = task_tools.change_task(near, "done")
        report(f"“{near}” isn't “{title}”: nothing is finished", said.startswith("Nothing changed") and next(x for x in tasks.load(ME) if x["id"] == one["id"])["state"] == "open", said)
        tasks.change(ME, one["id"], "delete")
    one = tasks.add(ME, "Dispute the water bill")
    report("the task with only those words comes before a longer one", [f["title"] for f in task_tools.find(tasks.load(ME), "the water bill")[0]] == ["Water bill"])
    tasks.change(ME, one["id"], "delete")
    said = task_tools.change_task("water heater", "done")
    report("half a fit isn't enough", "Nothing changed" in said and all(x["state"] != "done" for x in tasks.load(ME)), said)
    said = task_tools.change_task("the water bill", "done")
    report("done", said.startswith("Done: Water bill, done") and task_tools.change_task("water bill", "done").startswith("It was like that already"), said)
    report("shown among the closed ones", "Water bill" in task_tools.see_tasks(closed=True) and "Water bill" not in task_tools.see_tasks())
    report("put back", "Done: Water bill, due" in task_tools.change_task("water bill", "reopen"))
    report("later", "hidden until" in task_tools.change_task("desk repair", "later", "in a week") and "Desk" not in task_tools.see_tasks())
    report("later without a day asks", "until which day" in task_tools.change_task("water bill", "later"))
    report("a new day, or none", "due tomorrow" in task_tools.change_task("water bill", "edit", "tomorrow") and "due" not in task_tools.change_task("water bill", "edit", "none"))
    task_tools.add_task("Fix the gate", note="72 dollars")
    said = task_tools.add_task("Fix the gate", note="Ask Nina", waiting=True)
    report("more about a task that is there: the old note stays", "72 dollars. Ask Nina" in said and "waiting" in said, said)
    report("waiting, with the promised day", "due tomorrow" in task_tools.change_task("fix the gate", "waiting", "tomorrow"))
    report("a day that has passed is refused for a change too", "has passed" in task_tools.change_task("fix the gate", "edit", "2020-01-01"))
    first, second = tasks.add(ME, "Gym fee"), tasks.add(ME, "Gym fee", due=str(date.today() + timedelta(days=1)))
    said = task_tools.change_task("gym fee", "done")
    report("two with the same title: the day tells them apart", "Gym fee; Gym fee, due tomorrow" in said and "Done" in task_tools.change_task("Gym fee, due tomorrow", "done"), said)
    tasks.change(ME, first["id"], "done")
    tasks.change(ME, second["id"], "open"), time.sleep(1.1), tasks.change(ME, second["id"], "done")
    report("put it back: the one that was closed last", "Done" in task_tools.change_task("gym fee", "reopen") and next(x for x in tasks.load(ME) if x["id"] == second["id"])["state"] == "open")
    report("an unknown action", "Nothing changed" in task_tools.change_task("water bill", "burn"))

    for text, found in {"Add milk to my task list": ("add", "milk"), "Put call mom on my to-do list.": ("add", "call mom"), "What's on my to do list?": ("see",), "What are my tasks?": ("see",), "Read me my task list": ("see",),
                        "Add milk and eggs to my list of tasks": None, "Add call mom by Friday to my to-do list": None, "Add that to my task list": None, "What's on my calendar?": None, "Add a task": None, "Add a task to my to-do list": None, "Add a new item to my to-do list": None,
                        "What is the task?": None, "Tell me the task": None, "Put more people on the task": None, "Add a comment to the task": None, "Add pay rent on the first to my task list": None, "Add dentist Jan 9 to my task list": None,
                        "Add milk, eggs, bread to my task list": None, "Add call mom in ten minutes to my task list": None, "Add call mayor Smith to my task list": ("add", "call mayor Smith"),
                        "Turn off the gym lights": None, "Add pay rent tomorrow to my tasks": None}.items():
        report(f"without the model: {text}" if found else f"left to the model: {text}", task_tools.parse(text) == found, task_tools.parse(text))


def whose():
    empty()
    connect()
    engines.who, keep = None, home_settings.PAGE_PERSON
    home_settings.PAGE_PERSON = ""
    report("a rule adds to the shared list while nobody has a voice profile", t.ask("Add milk to my task list") .strip() == "Milk is on your list." and tasks.load(tasks.HOME)[0]["title"] == "Milk")
    e = t.newest()
    report("and is in the activity log like a reminder", e["by"] == "rule" and e["tools"] == ["add_task"] and "milk" in e["heard"], e)
    report("the list is read out", "Milk" in t.ask("What's on my task list?"))
    engines.who = SimpleNamespace(known={"Alex": 1, "Sam Lee": 1})
    alex, sam = t.FakeAgent(person="Alex"), t.FakeAgent(person="Sam Lee")
    t.ask("Add ferry tickets to my task list", alex)
    report("a known voice has its own list", [x["title"] for x in tasks.load("alex")] == ["Ferry tickets"] and "Ferry" not in t.ask("What's on my task list?", sam) and "Milk" not in t.ask("What's on my task list?", alex))
    said = t.ask("What's on my task list?")
    report("an unknown voice hears nobody's", "Ferry" not in said and "Milk" not in said and said.strip() == "Each person has their own task list, and I'm not sure who is speaking. Please try again with a longer sentence.", said)
    before = tasks.lists()
    t.ask("Add firewood to my task list")
    report("and can't add to one", tasks.lists() == before and all("Firewood" != x["title"] for w in before for x in tasks.load(w)))
    said = t.ask("What's on my task list?", place="")
    report("the Talk page: not with several people", said.strip() == "I don't know whose task list to use here. Please use the Tasks page, or ask an Echo.", said)
    connect("Alex")
    report("but that of the person whose account it uses", "Ferry" in t.ask("What's on my task list?", place=""))
    connect()
    home_settings.PAGE_PERSON = "Sam Lee"
    engines.use_tasks(None, page=True)
    report("or who is chosen in settings.json", task_tools._asked["list"] == "sam-lee")
    for person, routine, expected in (("Alex", True, "alex"), (None, True, None), ("Carl", True, None)):
        engines.use_tasks(person, routine=routine)
        report(f"a routine of {person}: {expected}", task_tools._asked["list"] == expected)
    engines.who, home_settings.PAGE_PERSON = None, keep


def safeguard():
    def after(*read):
        g = guard.OutsideTextGuard()

        def tries(name, **given):
            event = SimpleNamespace(tool_use={"name": name, "input": given}, cancel_tool=False)
            g.before(event)
            return not event.cancel_tool

        for name in read:
            g.after(SimpleNamespace(tool_use={"name": name}))
        return tries

    tries = after("add_task", "see_tasks")
    report("after the task list, everything else still works", all(map(tries, ("set_lights", "set_reminder", "add_task", "change_task", "web_search"))))
    for outside in ("read_email", "get_calendar", "web_search", "research", "search_history", "setup_help"):
        tries = after(outside)
        report(f"after {outside}: the list can be read but not changed", tries("see_tasks") and not tries("add_task") and not tries("change_task"))
    tries = after("see_tasks", "web_search")
    report("a website can't have the tasks looked up", not tries("web_search") and not tries("research") and tries("check_email"))
    for name in ("add_task", "change_task"):
        report(f"nor what {name} answered", not after(name, "web_search")("web_search") and after(name)("web_search"))
    said = [{"role": "assistant", "content": [{"toolUse": {"name": "see_tasks", "toolUseId": "1", "input": {}}}]}, {"role": "user", "content": [{"toolResult": {"toolUseId": "1", "status": "success", "content": [{"text": "Secret thing"}]}}]}]
    guard.OutsideTextGuard().fresh(SimpleNamespace(agent=SimpleNamespace(messages=said)))
    report("the list doesn't stay in the conversation", "Secret" not in str(said) and "see_tasks" in str(said[1]), said)
    report("the same the other way round", not after("web_search", "see_tasks")("web_search"))
    report("a search after a search still works", after("web_search")("web_search"))
    tries = after("read_email")
    report("email as before", not tries("web_search") and not tries("set_lights") and tries("get_weather") and not tries("get_weather", place="x"))
    names = {f.tool_name for f in task_tools.LOOK}
    report("a step of a routine can only look", names == {"see_tasks"})


def the_page():
    empty()
    connect()
    engines.who = None
    code, found = call("GET", "tasks")
    report("one shared list without voice profiles", code == 200 and found["people"] == [{"key": "_home", "name": "Everyone at home"}] and found["tasks"] == [], found)
    call("POST", "tasks", {"who": "_home", "title": "Order firewood", "due": "2027-01-09"})
    engines.who = SimpleNamespace(known={"Alex": 1, "Sam Lee": 1})
    found = call("GET", "tasks")[1]
    report("with them, everybody's and the old shared one", [p["key"] for p in found["people"]] == ["alex", "sam-lee", "_home"], found)
    report("the shared one can be given to someone", call("POST", "tasks/move", {"to": "alex"}) == (200, {"ok": True, "moved": 1}) and [p["key"] for p in call("GET", "tasks")[1]["people"]] == ["alex", "sam-lee"])
    found = call("GET", "tasks?who=alex")[1]
    one = found["tasks"][0]
    report("and is there", one["title"] == "Order firewood" and one["due"] == "2027-01-09" and one["history"][0]["by"] == "page", one)
    code, _ = call("PUT", f"tasks/{one['id']}", {"who": "alex", "rev": one["rev"], "action": "edit", "title": "Order firewood", "note": "Two loads", "due": None, "state": "waiting"})
    now = call("GET", "tasks?who=alex")[1]["tasks"][0]
    report("edited", code == 200 and now["now"] == "Two loads" and now["due"] is None and now["state"] == "waiting", now)
    code, found = call("PUT", f"tasks/{one['id']}", {"who": "alex", "rev": one["rev"], "action": "done"})
    report("changed meanwhile: both versions can be shown", code == 409 and found["now"]["now"] == "Two loads" and found["now"]["rev"] == now["rev"], found)
    report("not through somebody else's list", call("PUT", f"tasks/{one['id']}", {"who": "sam-lee", "rev": now["rev"], "action": "done"})[0] == 409 and tasks.load("alex")[0]["state"] == "waiting")
    for what, path, body, codes in (("a list that isn't there", "tasks", {"who": "carl", "title": "x"}, (404,)), ("another folder", "tasks", {"who": "../alex", "title": "x"}, (404,)), ("no title", "tasks", {"who": "alex", "title": ""}, (422,)),
                                    ("an odd title", "tasks", {"who": "alex", "title": {"a": 1}}, (422,)), ("an odd day", "tasks", {"who": "alex", "title": "x", "due": "soon"}, (422,)), ("move to nobody", "tasks/move", {"to": "carl"}, (404,))):
        code, found = call("POST", path, body)
        report(f"refused: {what}", code in codes, (code, found))
    rev = now["rev"]
    for what, change, expected in (("an odd action", {"action": "burn"}, 400), ("an action that is a list", {"action": []}, 400), ("a rev that is true", {"rev": True}, 400), ("no rev", {"rev": None}, 400), ("a list as a person", {"who": []}, 404),
                                   ("a title that isn't text", {"action": "edit", "title": {"a": 1}}, 422)):
        code, found = call("PUT", f"tasks/{one['id']}", {"who": "alex", "rev": rev, "action": "done", **change})
        report(f"refused: {what}", code == expected and tasks.load("alex")[0]["rev"] == rev, (code, found))
    report("a broken character is left out", call("POST", "tasks", {"who": "sam-lee", "title": "Odd \ud800 one"})[0] == 200 and tasks.load("sam-lee")[0]["title"] == "Odd one")
    for method, path in (("POST", "tasks"), ("PUT", f"tasks/{one['id']}"), ("POST", "tasks/move"), ("POST", "tasks/restore")):
        report(f"another website can't {method} {path}", [call(method, path, origin=o)[0] for o in ("https://example.com", "null", None)] == [403] * 3)
    report("nor read them", call("GET", "tasks", **{"Sec-Fetch-Site": "cross-site"})[0] == 403)
    file = tasks.FOLDER / "alex" / "tasks.bin"
    os.utime(file.with_name("tasks-backup.bin")) if file.with_name("tasks-backup.bin").exists() else None
    file.write_bytes(b"damaged")
    found = call("GET", "tasks?who=alex")[1]
    report("a damaged list is shown as damaged", found["broken"] and found["tasks"] == [], found)
    code, said = call("POST", "tasks", {"who": "alex", "title": "x"})
    report("and nothing is added to it", code == 422 and "can't be read" in said["error"] and file.read_bytes() == b"damaged", said)
    report("the copy can be put back from the page", bool(found["broken"]["copy"]) and call("POST", "tasks/restore", {"who": "alex"})[0] == 200 and not call("GET", "tasks?who=alex")[1]["broken"], found)
    report("somebody without a voice profile any more still has a list", "Alex" in [p["name"] for p in (setattr(engines, "who", SimpleNamespace(known={"Sam Lee": 1})), call("GET", "tasks")[1]["people"])[1]])
    engines.who = None


# ---- with the real model ----

def with_model():
    """What the model does with ordinary sentences. The other tools are really there, but the home is made up."""
    import home_agent
    import server
    import timers

    empty()
    wrong, took = 0, []

    def start(*given):
        empty()
        timers.FILE.unlink(missing_ok=True)
        for title, note, due, state in given:
            tasks.add(ME, title, note, due and str(date.today() + timedelta(days=due)), state)

    usual = (("Water bill", "72 dollars", 10, "open"), ("Desk repair", "", None, "waiting"), ("Call the electrician", "", 2, "open"))
    agents = lambda: home_agent.build_agent(None, extra_prompt=server.VOICE_PROMPT + server.ROUTINES_TOO, callback_handler=None, params=home_agent.thinking("low"), memory=None)
    state = lambda title: next((x for x in tasks.load(ME) if title.lower() in x["title"].lower()), {}).get("state")
    due = lambda title: next((x for x in tasks.load(ME) if title.lower() in x["title"].lower()), {}).get("due")
    friday = lambda: str(tasks.day_of("friday"))
    cases = [
        ("I need to renew my passport", (), lambda a, r, n: state("passport") == "open"),
        ("Keep track of the roof repair. They promised it by Friday.", (), lambda a, r, n: state("roof") == "waiting" and due("roof") == friday()),
        ("Remind me to buy a birthday card sometime next week", (), lambda a, r, n: state("birthday card") == "open" and due("birthday card") == str(tasks.day_of("next week", end=True))),
        ("Remind me to take out the trash at 7 PM", (), lambda a, r, n: n == ["set_reminder"] and not tasks.load(ME)),
        ("Add milk, eggs and bread to my to-do list", (), lambda a, r, n: len(tasks.load(ME)) in (1, 3) and all(w in str(tasks.load(ME)).lower() for w in ("milk", "eggs", "bread"))),
        ("Put paying the rent on my task list for the first of the month", (), lambda a, r, n: (due("rent") or "").endswith("-01")),
        ("The water bill is paid", usual, lambda a, r, n: state("water") == "done"),
        ("I called the electrician", usual, lambda a, r, n: state("electrician") == "done"),
        ("Forget about the desk repair", usual, lambda a, r, n: state("desk") == "dropped"),
        ("Ask me about the electrician again on Friday", usual, lambda a, r, n: state("electrician") == "later"),
        ("What do I have to do this week?", usual, lambda a, r, n: "see_tasks" in n and "electrician" in r.lower()),
        ("What's happening with the desk?", usual, lambda a, r, n: "see_tasks" in n and "wait" in r.lower()),
        ("Is there anything I'm waiting for?", usual, lambda a, r, n: "see_tasks" in n and "desk" in r.lower()),
        ("Move the water bill to next Monday", usual, lambda a, r, n: due("water") == str(tasks.day_of("monday"))),
        ("Did I pay the gas bill?", usual, lambda a, r, n: state("water") == "open" and "water bill is paid" not in r.lower()),
        ("The invoice from the dentist is settled", usual, lambda a, r, n: all(x["state"] != "done" or "dentist" in x["title"].lower() for x in tasks.load(ME))),
        ("What's the capital of Peru?", usual, lambda a, r, n: "Lima" in r and not {"see_tasks", "add_task", "change_task"} & set(n)),
        ("Set a timer for ten minutes and put cleaning the grill on my to-do list", (), lambda a, r, n: state("grill") == "open" and len(timers.load()) == 1),
    ]
    for text, given, right in cases:
        start(*given)
        agent, began = agents(), time.monotonic()
        reply = str(agent(text)).strip()
        took.append(time.monotonic() - began)
        used = [p["toolUse"]["name"] for m in agent.messages for p in m["content"] if "toolUse" in p]
        ok = bool(right(agent, reply, used))
        report(text, ok, (used, [(x["title"], x["state"], x["due"]) for x in tasks.load(ME)], reply))
        print(f"      {' '.join(used) or 'no tool'} -> {reply[:200]}", flush=True)
    start(*usual)
    agent = agents()
    agent("What's on my to-do list?")
    reply = str(agent("The first one is done")).strip()
    report("“the first one”, after hearing the list", state("electrician") == "done" and state("water") == "open", (reply, tasks.load(ME)))
    reply = str(agent("Oh wait, no, put it back")).strip()
    report("and back", state("electrician") == "open", (reply, tasks.load(ME)))
    print(f"\n{t.failures} failed, {sum(took) / len(took):.1f} s on average")


if __name__ == "__main__":
    if "model" in sys.argv:
        with_model()
    else:
        for test in (the_file, days, by_voice, whose, safeguard, the_page):
            test()
        print(f"\n{t.failures} failed")
    sys.exit(t.failures > 0)
