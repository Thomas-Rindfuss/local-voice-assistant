"""Runs the routines that have a time, when it comes."""

import asyncio
import logging

log = logging.getLogger("voice.routines")


class RoutineClock:
    def __init__(self, engines, alerts):
        self.engines, self.alerts = engines, alerts
        self.telling = set()  # what is still waiting for a chance to speak, so that it doesn't hold up the next routine

    async def run(self):
        while True:
            try:
                await self.check()
            except Exception:
                log.exception("routines failed")
                await asyncio.sleep(5)
            await asyncio.sleep(1)

    async def check(self, now=None):
        for routine in self.engines.routines.due(now):
            print(f"Routine: {routine['name']}", flush=True)
            try:
                result = await self.engines.run_due(routine)
                task = asyncio.create_task(self.tell(routine, result))
                self.telling.add(task)
                task.add_done_callback(self.telling.discard)
            except Exception:
                log.exception("the routine %s failed", routine["name"])
                self.engines.routines.ran(routine, "it stopped part way")

    async def tell(self, routine, result):
        try:
            await self.engines.tell_due(routine, self.alerts, *result)
        except Exception:
            log.exception("the routine %s couldn't be said", routine["name"])
