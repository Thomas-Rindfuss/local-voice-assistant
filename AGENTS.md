# Notes for AI coding agents

Local Personal Agent: a private AI agent for Windows that you can talk to. Speech, the language model and device control run on the PC. `README.md` explains the
design and the setup; this file is about changing the code.

```
Echo Dot or web page -> voice/server.py -> rules (agent/quick.py) ---------> device code -> spoken reply
                                      \-> Strands agent + local model -> tools -/
```

## Rules

- **Never print, log or commit keys or private data:** `*-key.txt`, `*.bin`, `agent/data/`, `agent/google/`, `settings.json`,
  `voice/echo.json`. `.gitignore` leaves them out; keep it so. Checking that a file exists is fine.
- **Don't switch real devices, set real timers or change saved data while testing.** Use the tests, which have made-up devices.
  In your own scripts, point `timers.FILE`, `tasks.FOLDER` and `home_agent.DATA` at a temporary folder first.
- **Ask the user before** downloading models or programs, changing their router, or updating their Echo. They do sign-ins and type
  passwords themselves.
- **Say "Done" only when the device confirmed it,** and "Nothing changed" otherwise. The model repeats what a tool says.
- **Text from outside is untrusted.** After a tool has read email, the calendar, the web or map listings, `agent/guard.py` blocks device
  control, reminders, changing tasks and memory for the rest of that request. A new tool is blocked there by default. Add it to `ALWAYS` only if it can do no harm.
- **What is remembered of an email** goes through `agent/screen.py` first. If that check fails, remember nothing. It can miss things, so
  never loosen the guard because of it.
- **Send as little as possible to outside services.** Requests use `home_settings.HOME`, which is rounded. `home_settings.EXACT` is only for distances on the PC: never send it or give it to the
  model. An address is sent only when the user types it into Settings and presses Find.
- **Whose email it is:** voice profiles and accounts per person are experimental. `google_tools.account()` decides which account a
  request may read. When in doubt it must refuse. Never call it a security lock in the docs.
- **Between people in the home, usefulness comes first:** keep their things apart where it costs nothing, without extra questions or refusals.
- **Lines spoken while waiting** are in `WAITING` in `voice/speech.py`. They play while the tool works. Keep them shorter than the lookup.
  `PAUSE_S` of silence follows, so the answer doesn't run into them.
- **Never keep a reply open with silence** while waiting for the model: the Dot would not hear a new request until the answer. Send
  `reply-coming` instead, which lights the ring. A Dot without our change ignores it.
- **Leave the web page on `127.0.0.1`.** It has no login. Every new address that changes something must refuse other websites: keep it behind
  `admin.only_our_page`. Show text from the server only as text, never as HTML.
- **The page never shows** keys, sign-ins or the ids in `settings.json`. The activity log leaves out private requests unless
  `activity_full_details` is on. A new tool that reads something private belongs in `PRIVATE` in `agent/guard.py`.

## Where things are

| File | What it does |
|---|---|
| `agent/home_agent.py` | The agent: its prompt, its list of tools, memory |
| `agent/quick.py` | The rules: simple commands done without the model |
| `agent/journal.py` | How devices were before the last change, for "undo that" and "no, the bedroom" |
| `agent/names.py` | Which device a spoken name means |
| `agent/lights.py` | The light tools, over `hue.py` and `kasa.py` |
| `agent/fans.py` | Tuya ceiling fans. `connect_fans.py` gets their keys |
| `agent/timers.py`, `voice/alerts.py` | Timers and reminders, and saying them aloud |
| `agent/tasks.py`, `agent/task_tools.py`, `voice/tasks_page.py`, `voice/web/tasks.js` | The task list. Every change goes through `tasks.py`, under one lock. `Engines.use_tasks()` decides whose list, never the model. Words from websites in a task are marked `outside`; `see_tasks` gives them only with `options=True` or `report`, and the result then counts as outside text (`FROM_OUTSIDE` in `guard.py`). |
| `agent/weather.py`, `places.py`, `web_search.py`, `google_tools.py` | Weather, local businesses, web search, read-only Gmail and Calendar |
| `agent/home_settings.py` | Reads `settings.json`. Every setting is optional |
| `voice/server.py` | The web page's server, and `Engines.ask()`, which chooses between rules and model |
| `voice/admin.py`, `voice/web/` | The web page: Talk, Tasks, Routines, Activity, Settings, Status, and who may use them |
| `voice/helper.py`, `voice/skills/`, `voice/web/helper.js` | The setup assistant in the corner of the page. Its tools only read, or make a card. Only `Helper.apply()`, called by the Apply button, or a spoken "yes" in `helper_voice.py` saves. Keep it that way: the log holds text from strangers |
| `voice/activity.py` | The activity log: how each answer came about, and what is left out |
| `voice/voices.py` | The voices to choose from, with their checksums. `voice/web/samples` has a recording of each. Only add voices that may be used commercially |
| `agent/web_pages.py`, `agent/research.py` | Reading public web pages safely, and finding an answer across several of them. Every address goes through `public()` and `clean()`: never open one another way |
| `agent/watches.py`, `voice/watching.py` | "Keeping an eye on": web pages that are read again every day. `watches.py` keeps them and compares (versions by code, other pages by their new lines), `watching.py` finds pages, reads them, lets the model judge new lines and tells the person. Only the person's own tap or typed address makes it read a page (`act(..., "page")`): no tool can do it |
| `voice/looks.py`, `agent/mailbox.py`, `agent/judging.py`, `agent/whats_new.py` | The looks at email and calendar. `looks.py` decides when and gives way (`step_aside()`), `mailbox.py` reads one person's account, `judging.py` is the form and its checks, `whats_new.py` keeps `state.bin` and words "what's new?" without the model. `tasks.from_email()` is the only way an email changes the list. On for everyone who has connected Google (`begin_for_new()` puts them in `"assistant": {"people"}`); whoever switches it off goes in `"off"` and it stays off. Before a new task is made, `judging.review()` compares it with everything that is on the list. An email older than what a task knows only goes in its history. Once a day after 3:00, `Looks.doubt()` compares tasks that look alike (`judging.pairs()`, `judging.doubt()`) and only notes a question. It is asked at the end of "what's new?", and `whats_new.reply_to()` understands the answer without the model. Then `tasks.join()`, `split()` or `keep_apart()`. `tasks._correct()` keeps what people corrected, in `corrections.bin`. Things count as told only after the reply was heard to the end (`Engines.told()`) |
| `voice/away.py` | What the phone app and Telegram share: stopping, old messages, whose "yes" it is, their timers. Their place names are in `timers.AWAY` |
| `voice/phone.py`, `voice/push.py`, `voice/web-phone/` | The phone app: its own server on port 8095, reached only through `tailscale serve`, and its alerts. Never put settings, logs or accounts there. Keys and push addresses are in `agent/data/phone.bin`: never print them |
| `voice/passkey.py` | Checks a Face ID approval from the phone, over one exact thing and once |
| `voice/mailing.py` | Drafts of emails that wait for an approval in the phone app |
| `voice/sending.py` | Hands an approved email to the sending program and asks what became of it |
| `set_up.py`, `Set up.cmd` | The guided setup for everything that needs a permission. It reads what is done from the files, and keeps nothing of its own |
| `sender/` | The sending program, the only one with Google's permission to send. It runs as LOCAL SERVICE from `Program Files` and sends only what a phone signed. A change here or in `voice/passkey.py` works only after running `Set up sending.cmd` again. Never add a way around the signature, and never let the model send |
| `voice/telegram.py` | Telegram: linking, questions, buttons and messages it starts itself. The token is in `agent/data/telegram.bin`: never print it |
| `voice/helper_voice.py` | The setup assistant on the Echos. Code reads out a change and takes the "yes", never the model. Only a known voice can change settings, and none that protect something (`CHANGES`). `Hearing.entry()` leaves out what mustn't be said aloud |
| `voice/looking.py` | Research that takes longer than the person waits: it goes on in the background, gives way, and says the answer later |
| `voice/speech.py` | Hearing, end of turn, the voice, pronunciation fixes |
| `voice/who.py` | Voice profiles: whose voice it is, and learning one. Without a profile nothing may change |
| `agent/history.py` | What each person with a profile said and was told, and the tool to search it |
| `agent/routines.py`, `voice/routine_clock.py` | Routines: their files, which one is meant, the tools to look them up and change them, and running the timed ones |
| `voice/echo.py` | The connection to each Echo, follow-up listening, and which Echo answers (`nearest()`) |

## Changing the rules

- **Keep them strict.** The whole sentence must fit and every device must be a known name. Anything that could be read in two ways goes
  to the model. Ten sentences too many for the model are better than one wrong action.
- Once a rule has acted, that request must not go to the model as well: it could act twice.
- First add sentences to `voice/tests/test_quick.py`, including ones that must **not** match.
- Don't add rules for things that could hurt someone or let someone in, such as motors, heaters, locks or garage doors.

## Adding a tool

`agent/fans.py` is a good example of a device, `agent/weather.py` of a lookup.

1. Write a function with `@tool` in its own file in `agent/`. The model reads the docstring: say when to use it, when not to, and
   what each argument means.
2. Return short, plain sentences, also when something fails. Don't raise errors at the model.
3. Add it to `tools=[...]` in `build_agent()` in `agent/home_agent.py`. If it controls a kind of device the prompt doesn't mention yet, add
   that to `SYSTEM_PROMPT`.
4. If it returns text written by other people, add its name to `PRIVATE` or `PUBLIC` in `agent/guard.py`. The sets there answer four different questions, so read their comments.
5. Put anything particular to one home in `settings.json`, with an empty entry in `settings.example.json` and a line in the README.
6. Add a made-up version of the device to `voice/tests/fake_hue.py`, and tests to `voice/tests/test_tools.py`: the tool itself, and a
   sentence for the model.

## Running and testing

Use `voice\.venv\Scripts\python.exe` for everything. Restart the voice server after changing a `.py` file, and run only one copy of it.

Run the tests from `voice`:

| Test | Needs the model server |
|---|---|
| `tests/test_quick.py` | No |
| `tests/test_tools.py` | No |
| `tests/test_admin.py` | No. With `--show` it serves the pages with made-up data on port 8092 |
| `tests/test_watches.py` | Only with `model`. What it keeps an eye on, with made-up pages |
| `tests/test_looks.py` | No. Looks at email and "what's new?", with made-up emails. Tests never use real email |
| `tests/judge_emails.py` | Yes. How well the model judges made-up emails |
| `tests/test_phone.py`, `tests/test_telegram.py` | No. With `--show` they serve the pages with made-up data, on ports 8096 and 8094 |
| `tests/test_sending.py`, `tests/test_set_up.py` | No. Sending and the guided setup, with a made-up Google, Tailscale and phone. Tests never use port 8097, where the real sending program is |
| `tests/test_tasks.py` | No. With `model` it tries ordinary sentences, and needs it |
| `tests/test_research.py` | No. With `model` it finds its way on made-up websites, and needs it |
| `tests/test_helper_voice.py` | No. With `model` it asks the voice assistant, and needs it |
| `tests/test_helper.py` | No. With `model` it asks the model about a made-up log, and needs it |
| `tests/test_live.py`, `tests/test_times.py`, `tests/test_who.py`, `tests/test_routines.py` | No |
| `tests/test_tts.py`, then `tests/test_listen.py` | No. The first makes the clips that the others use |
| `tests/test_tools.py model` | Yes |
| `tests/test_echo.py talking` (also `waiting`, `trouble`, `followup`, `alerts`, `two`, `nearest`, `learn`, `people`, `private`, `routines`) | Yes |
| `tests/test_server.py` | Yes |

After any change, run at least the first two. After changing a prompt or a tool's description, run `test_tools.py model` too. The model
words things differently each time, so run a failed model check again before changing code.

If a user would notice the change, add a line to `CHANGELOG.md` under today's date, in simple English.

The diagrams in `docs/img` are made by `docs/draw.py`: change that file, not the SVGs.

## Style

Short, plain code with few layers. Comments say why, not what. Text the user hears or reads is simple English.
