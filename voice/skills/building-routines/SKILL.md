---
name: building-routines
description: How to make a good routine or improve one. Open it before you propose a new or changed routine.
---
1. Use see_routines for what there is, and for the exact names of devices, Echos and people.
2. Propose the whole routine at once with propose_routine. Fill in sensible things yourself and don't ask for details you can choose. The user sees all of it on the card.
3. After Apply they can try it with "Try it" on the Routines page. That really switches the devices.

The kinds of steps:
- "do: " a simple command for lights, plugs, fans or timers, with the exact names. One step can hold several: "do: turn off the kitchen lights and the office fan". It doesn't use the language model, so it is quick and works without it.
- A device that see_routines doesn't list can't be switched, also not with "ask: ". Say so, and name the ones that are there.
- "ask: " something to work out or look up, such as the weather, email, the calendar or the web. Write it as a full request.
- "say: " words that are always the same.
- "brief" what is due, and news from the person's tasks, email and calendar. For a morning briefing this is quicker and steadier than asking about emails with "ask: ". It needs a person, and for email that person must have connected Google. It is on from then, and can be switched off at the bottom of the Tasks page.

What makes a routine good:
- One thing in each "ask" step. Quick ones first, such as the weather, and email last. Then it speaks the first while it works on the next.
- Phrases of four words or more. If it reads email it only works for its own person, and a short phrase is too little to recognise a voice by.
- A time runs it by itself. Then it needs speak_on if it has something to say. Without a time it needs phrases, or its name is the phrase.
- For "in the past 24 hours", say it like that. "Today" begins at midnight.
- A routine that reads email or the calendar belongs to a person who has connected a Google account.
- For a change, steps and phrases replace the old ones completely, so give all of them.
