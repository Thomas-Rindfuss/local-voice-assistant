# Changes

What you would notice when using or setting up the assistant, newest first. The full list is in the
[commits](https://github.com/Thomas-Rindfuss/local-personal-agent/commits/main).

## 2 January 2027

- **Delete tasks in the phone app:** swipe a task a little to the left for a **Delete** button, or all the way to delete it at once. **Undo** is there for five seconds.

## 1 January 2027

- **Fixed:** if the phone app was open while you linked the phone, **Allow alerts** didn't appear until you closed the app and opened it again. If alerts were on before you set the PC up again, they now come back by themselves where the phone allows it.
- **Keeping an eye on (experimental):** "check every morning whether there is new firmware for my router" is now a check of its own, and not a task that you could tick off by mistake. You choose the page that it reads, and it tells you when what you asked about changes.
  See [Keeping an eye on](README.md#keeping-an-eye-on).

## 31 December 2026

- **Fixed:** a new bill of $72.10 that is due on the 10th was told without its due date.
- **One guided setup:** `Set up.cmd` goes through the phone app, Google, Face ID and sending, and goes on where you stopped. See [the README](README.md#set-up-the-phone-app-google-and-sending).
- **Emails that you approve on your phone (experimental):** say "email Nina that I'm running late" and the assistant writes a draft. Your phone shows all of it, with **Send it**, **Comment**, **Edit** and **Decline**.
  **Send it** asks for Face ID or your fingerprint. The AI model can't send anything: a separate program sends an email only after it has checked your phone's signature over exactly that email. Until you set it up it is a trial. See [Writing emails](README.md#writing-emails).
- **Alerts for what it finds in your email:** your phone now also tells you about a new task and about progress, such as "shipped" or "delivered". Before, it did so only for what was due today or tomorrow. What one look finds comes as one alert,
  and what it finds before your hours for messages comes when they begin.
- **New name: Local Personal Agent.** It was called Local Voice Assistant. Old links to the repository still work. If the app on your phone still shows the old name, remove it from the Home Screen and add it again.
- **Phone app (experimental):** put the assistant on your phone's Home Screen. It has your tasks, its questions with buttons, and the chat, typed or spoken, also away from home. Alerts only say that something needs you, unless you choose otherwise.
  It needs Tailscale, which is free for personal use. Off until you link a phone on the Settings page. See [Phone app](README.md#phone-app).
- **Telegram (experimental):** ask questions from your phone, typed or as a voice message, and see your tasks with buttons for Done, Later and Drop. If you have connected Google, it also sends you a message when a task is due,
  and asks "Has it arrived?" with a button for each answer. Off until you connect a bot of your own on the Settings page. See [Telegram](README.md#telegram).
- **"What's new?" (experimental):** it tells you what is due and what changed in your tasks. If you have connected Google, it also looks at your email and calendar three times a day,
  adds what matters to your tasks, and tells you when you ask or in a routine. You can switch that off on the Tasks page. See [What's new](README.md#whats-new).
- **Better research for tasks:** it searches in several ways, compares at least ten websites where it can, and reads the price of each size.
  A repeated search updates the options that are saved already, and pages that wouldn't open are listed with a link. See [Looking things up](README.md#looking-things-up).
- **"Are they the same thing?":** if two tasks may be one, such as something you planned to buy and its order, "what's new?" ends with that question. Say "yes" and they become one task,
  or "no" and it doesn't ask again. "Separate them again" takes it back.
- **"Has it arrived?":** some shops and delivery companies never say so. The day after a delivery was expected, "what's new?" asks. A "yes" finishes the task, and after a "no" it asks again a few days later.
- **Numbers that you can follow:** dates and amounts are spoken in words ("January first, twenty twenty-seven", "forty-five dollars and ninety-eight cents"), and "what's new?" says only the end of a long tracking number.
- **Look again on a day:** "look on January 8 whether the chair has been sent".
- **The history of a task is easier to read:** a heading for each step, and a click opens the rest.

## 30 December 2026

- **Tasks remember how things stand (experimental):** say "I ordered the desk chair, it comes on January 8", and later ask "what's happening with the chair?" Each task
  can keep where it stands, the next date, order numbers, a history, your own notes, and options with prices and links. "Find me some places to buy a desk chair" looks on the web and saves a
  report with its sources, and the options, with the task that fits or a new one. See [Tasks](README.md#tasks).
- **"The milk is done"** finishes a task at once, without the language model.
- **A task list (experimental):** say "I need to renew my passport", "the water bill is paid" or "what do I have to do this week?", or use the new Tasks page.
  Each person with a voice profile has their own list. This is phase 1: later it should also keep the list up to date from email and the calendar.
  See [Tasks](README.md#tasks), also for what is still to come.
- **A setup assistant on the web page:** "Ask for help" at the bottom right opens a chat that explains what the assistant did, answers questions
  about setting it up, and prepares changes to settings, the voice and routines. You can type or talk. It saves nothing until you press Apply. See
  [The setup assistant](README.md#the-setup-assistant).
- **The setup assistant on every Echo:** ask "Why did you do that?" or "Is everything working?", or say "Use the 24-hour clock". It reads out the exact change
  and saves it only after your "yes". Changing settings needs a voice profile. See [Asking an Echo](README.md#asking-an-echo).
- **Looking things up properly:** besides a web search, it can now open web pages and follow their links to find an answer. If that takes longer than
  about 15 seconds, it goes on in the background and tells you later, after 5 minutes at most. You can change that under Settings. See
  [Looking things up](README.md#looking-things-up).
- **Reminders and timers repeat sooner:** the next time comes after 3 seconds. For a reminder it was about 16, for a timer about 5.
- **Version numbers are spoken clearly:** "5.1.4" is now said as "5 point 1 point 4".
- **Email by the hour:** "unread emails from the past 24 hours" now means exactly that, at any time of day, and leaves out promotions.

## 29 December 2026

- **Pages to manage it:** the web page now also has Routines, Activity, Settings and Status, and a new look that fits small screens. Settings
  work without a restart. See [The web page](README.md#the-web-page).
- **"Why did it do that?"** The Activity page shows what it heard, whether the rules or the model answered, its thinking, the tools and the times. It is
  kept for 7 days, and private requests are left out unless you switch on full details. See
  [The activity log](README.md#the-activity-log).
- **The nearest shop, from your address:** you can look up your address under Settings. The exact position stays on your PC. See
  [Your home address](README.md#your-home-address).
- **Choose its voice:** 19 voices with samples. One is downloaded only when you choose it.
- **Routines for each person:** the Routines page can show one person's routines, and lets you choose whose Google account a routine uses.
- **Connecting Google asks first:** it says who on your PC could see the email and calendar, and that they can show up in the local log.
- **Fixed:** saving a routine twice within a moment could leave the old version in use.
- **Voice profiles, optional and experimental:** say "set up my voice profile" to an Echo. Each person then has their own conversation, long-term
  memory and searchable history. A voice it doesn't know gets a temporary conversation, forgotten after 60 seconds. Without a
  profile, everything works as before. See [Voice profiles](README.md#voice-profiles).
- **Email and calendar for each person, experimental:** each person with a profile can connect their own Google account, and an Echo
  opens it only for their voice. This is not a security lock: a recording or a similar voice could fool it.
- **Short follow-ups are trusted:** for 60 seconds after a clearly recognised sentence is answered, a short one counts as the same
  person. Change it with `same_person_seconds`.
- **Better answers about email:** it now opens the emails and tells you what they say, can go through a day you name (also what you
  have already read), and gives the right number. Ask for emails from a person, and it remembers their address. See
  [Email](README.md#email).
- **Asking on about an email:** the assistant remembers which emails it opened and what it told you. The emails get a separate local check for
  hidden orders. An email that looks suspicious isn't noted.
- **Interrupting an answer** with the wake word no longer sometimes lets the old answer go on.
- **Packages:** "Where's my package?" finds the shipping emails and tells you what they say. There is no live tracking.
- **It thinks briefly before it answers.** That adds about 1.4 seconds to questions for the model, and it now gets sums and clock times
  right that it got wrong. Simple commands are as fast as before. Timed routines think longer. Change it with `thinking` in
  `settings.json`. See [Thinking](README.md#thinking-before-it-answers).
- **The Echo's ring stays lit while you wait,** and "Hey Jarvis" works then too. This needs the new version of our
  [change to the Dot](docs/follow-up-listening/README.md). Without it, everything works as before.
- **A short pause** between "Let me look that up" and the answer.
- **No long silence:** before a slow lookup, such as email or a web search, it says a short line like "Let me go through your emails."
  while it is already looking.
- **Routines:** steps that run when you say a phrase or at a set time. Make them by talking, or edit their files. See
  [Routines](README.md#routines).
- **Gmail and Google Calendar** now work with a real account. `Connect Google.cmd` has clearer steps, tests the connection, and
  warns if Google will end the sign-in after 7 days.
- **New settings:** `voices` in `settings.json` sets how sure a match must be, and how long things are remembered. `page_person` says whose
  Google account the web page uses.

**If you already have an earlier version installed,** it needs one new package and one new model (27 MB). Run these again:

```powershell
voice\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
```

```powershell
voice\.venv\Scripts\python.exe download_models.py --speech
```

## 28 December 2026

- **Several Echos:** put one in each room, and the one that hears you most clearly answers. A timer rings on the Echo where
  you set it, and a reminder is said on all of them. See [Several Echos](README.md#several-echos).
- **Clock times are spoken as words,** because the voice often got "11:09" wrong.
- **24-hour clock:** put `"clock": 24` in `settings.json`.
- **Follow-up listening** for the Echo Dot is included as [a patch with steps](docs/follow-up-listening/README.md).
- **Setup:** turn the Dot's wake sound off, or it can hear its own tone as speech.

An `echo.json` with one Echo works as before.

## First public version, 28 December 2026

- Talk to it through a web page or an Echo Dot. Speech, the language model and device control run on your PC.
- Hue lights, Kasa lights and plugs, Tuya ceiling fans, timers, reminders, weather, local businesses and web search.
- Read-only Gmail and Google Calendar, not yet tested with a real account.
