"""Research on the web that can take longer than anyone wants to wait for.

A question that was just asked gets a short try. If that isn't enough, the same work goes on in the background, the person hears that,
and the answer is said when it is there, on the Echo where they asked (or on the page). At the latest after "research_minutes" in
settings.json. In the background it gives way: an Echo, a routine and the chat on the page all go first at the model.

What is still running when the server stops is lost.
"""

import asyncio
import contextlib
import json
import logging
import re
import time
from datetime import date

import home_settings
import research
import task_tools
import tasks
import web_pages
from activity import Entry, reads_private
from guard import LOOK_UP
from strands import tool

WAIT_S = 15  # how long a spoken question waits for the answer
ROUTINE_WAIT_S = 45  # and a step of a routine, where nobody stands waiting
MOST = 3  # in the background at once
FAILED = "The research stopped with an error."
MOST_CLOSED = 1000  # lines in the list of sites that wouldn't open
FRESH_S = 600  # the same question again within this time gets the answer that was found

log = logging.getLogger("voice.looking")


def remember_closed(pages: list) -> None:
    """Lists the sites that wouldn't open, with the reason, to see later what the reader lacks. On this PC only, without the question or the address of the page."""
    file = tasks.FOLDER / "unopened.jsonl"
    try:
        tasks.FOLDER.mkdir(parents=True, exist_ok=True)
        lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
        lines += [json.dumps({"at": str(date.today()), "site": web_pages.site(url), "why": why}) for url, why in pages]
        file.write_text("\n".join(lines[-MOST_CLOSED:]) + "\n", encoding="utf-8")
    except (OSError, UnicodeError) as e:
        log.warning("the list of sites that wouldn't open couldn't be written: %s", e)


def same(one: str, other: str) -> bool:
    """Do two questions ask for the same? Every number has to be the same, and most of the words."""
    a, b = (set(re.findall(r"\w+", text.lower())) for text in (one, other))
    numbers = [{word for word in words if any(c.isdigit() for c in word)} for words in (a, b)]
    return numbers[0] == numbers[1] and len(a & b) >= 0.6 * len(a | b)


class Asked:
    """Who the present request is from, and where the answer has to go."""

    def __init__(self, stop, agent=None, person=None, speak_on=None, page=False, wait=WAIT_S, unknown=False):
        self.stop, self.agent, self.person, self.speak_on, self.page, self.wait, self.unknown = stop, agent, person, speak_on, page, wait, unknown


class Job:
    def __init__(self, question, about, asked):
        self.about, self.asked = " ".join(about.split())[:60] or "what you asked", asked
        self.live, self.call, self.aside, self.task, self.entry = True, None, False, None, None  # live: the person is waiting for it
        self.research = None
        self.question = question
        self.keep, self.quiet = None, False  # keep: (whose list, the task) it is for. quiet: asked on the Tasks page, which shows it by itself


class Looking:
    def __init__(self, engines, ask):
        """ask fills in one form with the model (research.asker)."""
        self.engines, self.model, self.alerts, self.asked, self.jobs = engines, ask, None, None, []
        self.found = []  # (when, for which conversation, the question, what the tool said)
        self.one = asyncio.Lock()  # several in the background take turns

    # ---- giving way ----

    def step_aside(self):
        """Somebody needs the model now. The step that this cuts off is done again later."""
        for job in self.jobs:
            if not job.live and job.call and not job.call.done():
                job.aside = True
                job.call.cancel()

    def busy(self) -> bool:
        helper = self.engines.helper
        return self.engines.agent_lock.locked() or bool(helper and any(c.turn for c in helper.chats.values()))

    async def step(self, job, text, form):
        """One form from the model. In the background it waits for its turn, and starts again if it had to give way."""
        while True:
            live = job.live
            async with contextlib.nullcontext() if live else self.one:
                while not live and self.busy():
                    await asyncio.sleep(0.1)
                job.aside, job.call = False, asyncio.create_task(self.model(text, form))
                try:
                    return await job.call
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling() or not job.aside:  # stopped, or out of time
                        job.call.cancel()
                        raise

    # ---- the tools ----

    async def work(self, job) -> dict:
        """The research, and if it is for a task, saving what it found there."""
        found = await job.research.run(home_settings.RESEARCH_MINUTES * 60 * research.DEEP_TIME - research.WRAP_S if job.keep else home_settings.RESEARCH_MINUTES * 60)  # saving takes a step more
        if closed := job.research.unopened():
            remember_closed(closed)
            found["closed"] = list(dict.fromkeys(web_pages.site(url) for url, why in closed if why not in research.GONE))[:5]
        if job.keep:
            who, task = job.keep
            options, report = await job.research.write_up(found)
            trouble = "the search didn't work. Try again later" if job.research.failed and not report else ""
            try:
                try:
                    saved, kept = await asyncio.to_thread(tasks.keep, who, task["id"], job.question, options, report, trouble)
                except tasks.Changed:
                    raise
                except tasks.Refused:  # the file was in use, perhaps
                    await asyncio.sleep(1)
                    saved, kept = await asyncio.to_thread(tasks.keep, who, task["id"], job.question, options, report, trouble)
                words = " and ".join(w for w in (f"{saved} {'option' if saved == 1 else 'options'}" if saved else "", "a report" if kept else "") if w)
                found["kept"] = f"Saved with the {'new ' if task.get('new') else ''}task {task['title']}: {words}." if words else f"Nothing new was saved with the {'new ' if task.get('new') else ''}task {task['title']}."
            except tasks.Refused as e:
                found["kept"] = f"Nothing was saved with the task {task['title']}: {e}"
        return found

    def look_for_page(self, who: str, task: dict, question: str) -> str:
        """Asked on the Tasks page: it goes on in the background at once, and nothing is said aloud. Returns what is wrong, or nothing."""
        if len(self.jobs) >= MOST:
            return f"{MOST} things are being looked up already. Try again when those are done."
        if any(job.keep and job.keep[1]["id"] == task["id"] for job in self.jobs):
            return "Something is being looked up for this task already."
        job = Job(question, task["title"], Asked(asyncio.Event(), page=True))
        job.live, job.quiet, job.keep = False, True, (who, task)
        job.research = research.Research(question, lambda text, form: self.step(job, text, form), deep=True)
        job.entry = Entry(question, "", None, "", by="later", full=home_settings.FULL_DETAILS)
        self.jobs.append(job)
        job.task = asyncio.create_task(self.work(job))
        job.teller = asyncio.create_task(self.finish(job))
        return ""

    async def look(self, question: str, about: str = "", keep=None) -> str:
        asked = self.asked
        if not asked:
            return "This isn't possible here."
        self.found = [f for f in self.found if time.monotonic() - f[0] < FRESH_S]
        for _, agent, before, said in reversed(self.found):
            if not keep and agent is asked.agent and agent is not None and same(question, before):
                return said
        going = next((job for job in self.jobs if job.asked.agent is asked.agent and asked.agent is not None and same(question, job.question)), None)
        if going and keep and not going.task.done():
            if going.keep and going.keep[1]["id"] != keep[1]["id"]:
                return f"Not started: this is being looked up for the task {going.keep[1]['title']} already. Tell the user to ask again when that is done."
            going.keep = keep
            return f"You are looking this up already. It will be saved with the task {keep[1]['title']} and said by itself when it is there. Tell the user only that."
        if going:
            return "You are looking this up already. The answer will be said by itself when it is there. Tell the user only that."
        if len(self.jobs) >= MOST:
            return f"Not started: {MOST} things are being looked up already. Tell the user to ask again when those are done."
        job = Job(question, about, asked)
        job.keep = keep
        job.research = research.Research(question, lambda text, form: self.step(job, text, form), deep=bool(keep))
        job.began = time.monotonic()
        self.jobs.append(job)
        job.task = asyncio.create_task(self.work(job))
        try:
            while not job.task.done() and time.monotonic() - job.began < asked.wait and not asked.stop.is_set():
                await asyncio.wait([job.task], timeout=0.1)
        except asyncio.CancelledError:
            asked.stop.set()
            raise
        finally:
            if asked.stop.is_set() or job.task.done():
                job.task.cancel()
                self.jobs.remove(job)
        if asked.stop.is_set():
            return "Stopped."
        if job.task.done():
            return self.result(job)
        job.entry = Entry(question, "" if asked.page or not isinstance(asked.speak_on, str) or asked.speak_on == "all" else asked.speak_on, asked.person, "",
                          reads_private(getattr(asked.agent, "messages", None) or []), by="later", unknown=asked.unknown, full=home_settings.FULL_DETAILS)
        job.live = False
        if job.call and not job.call.done():  # the model has to answer the person first
            job.aside = True
            job.call.cancel()
        job.teller = asyncio.create_task(self.finish(job))
        return ("NOT FOUND YET. You go on looking in the background, and the answer will be said aloud by itself when it is there. "
                "Tell the user only that, in one short sentence. Don't answer the question now, and don't use this tool again for it.")

    def result(self, job) -> str:
        if job.task.cancelled() or (wrong := job.task.exception()):
            log.error("research failed", exc_info=None if job.task.cancelled() else wrong)
            return FAILED + " Tell the user that you couldn't look it up."
        looked = "; ".join(f"{what} {about}: {result}" for what, about, result, _ in job.research.trail)
        said = research.in_words(job.task.result())
        self.found.append((time.monotonic(), job.asked.agent, job.question, said))
        return said + f"\n(What was done, not for the user: {looked[:1500]})"

    def tools(self, for_tasks=True) -> tuple:
        """for_tasks=False: without the one that saves with a task, for a routine."""
        async def look_it_up(question: str, about: str = "") -> str:
            return await self.look(question, about)

        look_it_up.__name__, look_it_up.__doc__ = "research", research.ABOUT

        async def for_task(which: str, title: str, question: str, start_new: bool = False) -> str:
            if len(self.jobs) >= MOST:
                return await self.look(question, which)  # it says that it is too much, and no task is started for it
            try:
                await asyncio.to_thread(task_tools.can_keep)
            except tasks.Refused as e:  # nobody's list, or it can't be read: the answer is still worth having
                return f"{await self.look(question, which)}\n(It can't be kept on a task list. {e})"
            try:
                who, task = await asyncio.to_thread(task_tools.for_lookup, which, title, question, start_new)
            except tasks.Refused as e:
                return f"Nothing was looked up: {e}"
            said = ""
            try:
                said = await self.look(question, re.sub(r"^(?:buy|get|find|order|choose|pick) ", "", which.strip(), flags=re.I), (who, task))
            finally:
                if task.get("new") and said.startswith(("Not started", FAILED)) or task.get("new") and said in ("", "Stopped.", "This isn't possible here."):
                    if not any(job.keep and job.keep[1]["id"] == task["id"] for job in self.jobs):
                        with contextlib.suppress(tasks.Refused):  # nothing came of it. If it was changed since, it stays
                            await asyncio.to_thread(tasks.change, who, task["id"], "delete", rev=task["rev"])
            if said.startswith("NOT FOUND YET"):
                said += f" Also say that it will be on their list, with the {'new ' if task.get('new') else ''}task {task['title']}."
            return said

        for_task.__name__, for_task.__doc__ = LOOK_UP, research.FOR_TASK

        @tool
        async def stop_research() -> str:
            """Stop looking things up in the background. Only when the user says that it isn't needed any more, such as "stop looking"."""
            asked, others = self.asked, [job for job in self.jobs if not job.live]
            going = [job for job in others if asked and (job.asked.agent is asked.agent or job.asked.person == asked.person and (asked.person or not job.asked.agent))]
            for job in going:
                job.task.cancel()
            new = [job.keep[1]["title"] for job in going if job.keep and job.keep[1].get("new")]
            return f"Stopped looking up: {', '.join(job.about for job in going)}." + (f" Still on their list: {', '.join(new)}." if new else "") if going else "What is being looked up is for somebody else, so it goes on." if others else "Nothing was being looked up any more."

        return (tool(look_it_up), stop_research, *([tool(for_task)] if for_tasks else []))

    # ---- when it is done ----

    async def finish(self, job):
        """Wait for the answer, put it in the conversation, and say it."""
        asked, entry, trouble = job.asked, job.entry, ""
        try:
            try:
                found = await job.task
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                entry.stopped = True
                return
            except Exception as e:
                log.exception("research in the background failed")
                found, trouble = {"answer": "I couldn't look it up, because something went wrong.", "known": False, "sites": []}, f"It stopped with an error: {type(e).__name__}. "
                if job.keep:
                    found["kept"] = f"The task {job.keep[1]['title']} is on your list." if job.keep[1].get("new") else ""
                    with contextlib.suppress(tasks.Refused):
                        await asyncio.to_thread(tasks.keep, job.keep[0], job.keep[1]["id"], job.question, [], None, "it stopped with an error. Try again later")
            finally:
                self.jobs.remove(job)
            if not trouble:
                self.found.append((time.monotonic(), asked.agent, job.question, research.in_words(found)))
            words = f"Here's what I found about {job.about}. " if found["known"] else f"About {job.about}. "
            words += found["answer"] + (f" That's from {found['sites'][0]}." if found["sites"] and found["known"] else "")
            if found.get("kept"):
                words += f" {found['kept']}"
            entry.said = words
            if job.quiet:
                return
            await self.remember(job, words)
            if await self.alerts.tell({"speak_on": asked.speak_on, "page": asked.page, "person": asked.person}, words) is None:
                trouble += "There was nowhere to say it. It is in the conversation, for when they ask. "
        finally:
            entry.trouble += trouble
            for what, about, result, seconds in job.research.trail:
                entry.steps.append({**Entry._tool({"search": "web_search", "open": "open_page"}[what], {"what": about}, result), "seconds": seconds, "together": False, "failed": False})
            entry.names.add(LOOK_UP if job.keep else "research")
            entry.full = entry.full and home_settings.FULL_DETAILS  # it may have been switched off meanwhile
            if self.engines.activity:
                self.engines.activity.add(entry)

    async def remember(self, job, words):
        """So that "tell me more about that" works afterwards."""
        async with self.engines.agent_lock:
            agent, person = job.asked.agent, job.asked.person
            if not agent and (not (known := self.engines.who.known if self.engines.who else ()) or person in known):  # it was a routine
                agent = await asyncio.to_thread(self.engines.agent_for, person, "")
            if job.asked.unknown:  # forgets what that voice said before, if its time is over
                agent = await asyncio.to_thread(self.engines.agent_for, None, job.asked.speak_on)
            if agent:
                await self.engines.remember(agent, self.engines.exchange(f"(The research about {job.about} is finished. You say the answer aloud now.)", [], words))
                self.engines.keep(agent, f"(Looked up: {job.question})", words, {LOOK_UP if job.keep else "research"})

    async def close(self):
        for job in self.jobs:
            job.task.cancel()
