"""Stops text in an email, calendar or web page from setting off other tools.

Such text is written by other people, and could try to give the agent orders. Once the agent has read some,
the rest of that request can only use tools that can't do harm: it can't control the home, save memories,
set reminders, or send what it read out in a web search.

When the request ends, that text is taken out of the conversation, before it is saved. So the next request starts fresh.
The agent's own reply stays: it could still carry something over, so this lowers the risk and doesn't remove it.
"""

from strands.hooks import AfterInvocationEvent, AfterToolCallEvent, BeforeInvocationEvent, BeforeToolCallEvent, HookProvider

PRIVATE = {"check_email", "read_email", "get_calendar", "search_history"}  # past replies can repeat outside text
PUBLIC = {"web_search", "find_places"}
ALWAYS = PRIVATE | {"get_time", "get_weather", "set_timer", "list_timers"}
REMOVED = "(Removed after that request. Use the tool again if this is needed.)"


class OutsideTextGuard(HookProvider):
    def __init__(self):
        self.read = set()

    def register_hooks(self, registry, **kwargs):
        registry.add_callback(BeforeInvocationEvent, self.fresh)
        registry.add_callback(AfterInvocationEvent, self.fresh)
        registry.add_callback(AfterToolCallEvent, self.after)
        registry.add_callback(BeforeToolCallEvent, self.before)

    def fresh(self, event):
        self.read.clear()
        outside = set()
        for message in event.agent.messages:
            for part in message["content"]:
                if (use := part.get("toolUse")) and use["name"] in PRIVATE | PUBLIC:
                    outside.add(use["toolUseId"])
                elif (result := part.get("toolResult")) and result["toolUseId"] in outside:
                    result["content"] = [{"text": REMOVED}]

    def after(self, event):
        if event.tool_use["name"] in PRIVATE | PUBLIC:
            self.read.add(event.tool_use["name"])

    def before(self, event):
        if not self.read:
            return
        name, private = event.tool_use["name"], self.read & PRIVATE
        allowed = name in ALWAYS or (name in PUBLIC and not private)
        if name == "get_weather" and private and (event.tool_use.get("input") or {}).get("place"):
            allowed = False  # the place name goes to the weather service
        if not allowed:
            event.cancel_tool = ("Not allowed in the same request as reading email, the calendar, the web or past conversations. "
                                 "Tell the user to ask for it separately.")
