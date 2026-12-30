"""Research on the web that can take longer than anyone wants to wait for.

A question that was just asked gets a short try. If that isn't enough, the same work goes on in the background, the person hears that,
and the answer is said when it is there, on the Echo where they asked (or on the page). At the latest after "research_minutes" in
settings.json. In the background it gives way: an Echo, a routine and the chat on the page all go first at the model.

What is still running when the server stops is lost.
"""

import asyncio
import contextlib
import logging
import re
import time

import home_settings
import research
from activity import Entry, reads_private
from strands import tool

WAIT_S = 15  # how long a spoken question waits for the answer
ROUTINE_WAIT_S = 45  # and a step of a routine, where nobody stands waiting
MOST = 3  # in the background at once
FRESH_S = 600  # the same question again within this time gets the answer that was found

log = logging.getLogger("voice.looking")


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

    async def look(self, question: str, about: str = "") -> str:
        asked = self.asked
        if not asked:
            return "This isn't possible here."
        self.found = [f for f in self.found if time.monotonic() - f[0] < FRESH_S]
        for _, agent, before, said in reversed(self.found):
            if agent is asked.agent and agent is not None and same(question, before):
                return said
        if any(job.asked.agent is asked.agent and asked.agent is not None and same(question, job.question) for job in self.jobs):
            return "You are looking this up already. The answer will be said by itself when it is there. Tell the user only that."
        if len(self.jobs) >= MOST:
            return f"Not started: {MOST} things are being looked up already. Tell the user to ask again when those are done."
        job = Job(question, about, asked)
        job.research = research.Research(question, lambda text, form: self.step(job, text, form))
        job.began = time.monotonic()
        self.jobs.append(job)
        job.task = asyncio.create_task(job.research.run(home_settings.RESEARCH_MINUTES * 60))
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
            return "The research stopped with an error. Tell the user that you couldn't look it up."
        looked = "; ".join(f"{what} {about}: {result}" for what, about, result, _ in job.research.trail)
        said = research.in_words(job.task.result())
        self.found.append((time.monotonic(), job.asked.agent, job.question, said))
        return said + f"\n(What was done, not for the user: {looked[:1500]})"

    def tools(self) -> tuple:
        async def look_it_up(question: str, about: str = "") -> str:
            return await self.look(question, about)

        look_it_up.__name__, look_it_up.__doc__ = "research", research.ABOUT

        @tool
        async def stop_research() -> str:
            """Stop looking things up in the background. Only when the user says that it isn't needed any more, such as "stop looking"."""
            asked, others = self.asked, [job for job in self.jobs if not job.live]
            going = [job for job in others if asked and (job.asked.agent is asked.agent or job.asked.person == asked.person and (asked.person or not job.asked.agent))]
            for job in going:
                job.task.cancel()
            return f"Stopped looking up: {', '.join(job.about for job in going)}." if going else "What is being looked up is for somebody else, so it goes on." if others else "Nothing was being looked up any more."

        return tool(look_it_up), stop_research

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
            finally:
                self.jobs.remove(job)
            if not trouble:
                self.found.append((time.monotonic(), asked.agent, job.question, research.in_words(found)))
            words = f"Here's what I found about {job.about}. " if found["known"] else f"About {job.about}. "
            words += found["answer"] + (f" That's from {found['sites'][0]}." if found["sites"] and found["known"] else "")
            entry.said = words
            await self.remember(job, words)
            if await self.alerts.tell({"speak_on": asked.speak_on, "page": asked.page}, words) is None:
                trouble += "There was nowhere to say it. It is in the conversation, for when they ask. "
        finally:
            entry.trouble += trouble
            for what, about, result, seconds in job.research.trail:
                entry.steps.append({**Entry._tool({"search": "web_search", "open": "open_page"}[what], {"what": about}, result), "seconds": seconds, "together": False, "failed": False})
            entry.names.add("research")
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
                self.engines.keep(agent, f"(Looked up: {job.question})", words, {"research"})

    async def close(self):
        for job in self.jobs:
            job.task.cancel()
