# Local Personal Agent

A personal AI agent that runs on your own Windows PC. Talk to it at home or from your phone. It answers questions, controls your lights and
fans, keeps your to-do list, and can keep up with your email and calendar. Speech recognition, the language model, the voice and the device
control are all local. Only weather, web search and research, local business lookup and, if you connect them, Google, the phone app and Telegram use the internet.

You can talk to it through a [web page](#the-web-page) on your PC, or through one or more Echo Dots running
[echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist).

## What it does

- **Simple commands skip the language model.** "Set the kitchen to 50% and turn off the bedroom lights" is understood by
  strict rules in `agent/quick.py`. Anything they can't read with certainty goes to the model.
- **Follow-ups:** "now set them to 20%", "and the bedroom as well", "no, the bedroom" and "undo that".
- **Several Echos, one assistant:** put one in each room. If more than one hears you, only the one that hears you most
  clearly answers. See [how it decides](#several-echos).
- **Voice profiles (experimental, optional):** it can tell who is speaking to an Echo, and give each person their own conversation
  memory, email and calendar. See [Voice profiles](#voice-profiles).
- **Routines:** a few steps that run when you say a phrase, or at a set time. See [Routines](#routines).
- **A web page to manage it:** edit routines, change settings, pick a voice, and see why it did what it did. See [The web page](#the-web-page).
- **A setup assistant, on that page and on every Echo:** ask it why something happened, how something works, or to change a setting. See [The setup assistant](#the-setup-assistant).
- Philips Hue lights, Kasa lights and plugs, and Tuya-based ceiling fans, all over the local network.
- **A task list for each person (experimental):** "add milk to my task list", "the water bill is paid", "what do I have to do this week?" See [Tasks](#tasks).
- **It keeps up with your email and calendar (experimental):** ask "what's new?" to hear what needs you. See [What's new](#whats-new).
- Timers, reminders, weather, local business lookup ("when does the pharmacy close?") and web search.
- **Looking things up properly:** it opens web pages and follows their links, and if that takes long it tells you the answer later. See [Looking things up](#looking-things-up).
- Read-only Gmail and Google Calendar.
- `agent/guard.py` blocks device control for the rest of a request once the model has read an email, the calendar or anything
  from the web.

On an RTX 5080, simple light commands started getting a spoken reply about 1.3 seconds after the end of speech (two
commands), and questions to the model after about 1.9 seconds (median of ten, without tools and with thinking off). The short
[thinking](#thinking-before-it-answers) that is now usual adds about 1.4 seconds.

## The web page

> **The people who share this assistant have to trust each other.** The page has no login, so it can't tell who is using it. Anyone who can open it
> on that PC can see, change and try everybody's routines, including ones that read someone's email or calendar. It is meant for one household.
>
> For email and the calendar, this only matters if somebody links a Google account. That is optional and off until they do it themselves, and
> `Connect Google.cmd` tells them this and asks before they sign in. The logs stay on your PC, and nothing of them goes to the cloud.

The voice server includes a web page to talk to the assistant and to manage it. It opens by itself when you start
`voice\Start Voice.cmd`, or go to http://localhost:8090 on the same PC. It fits a phone-sized window as well as a large one, and
follows your light or dark theme.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/page-dark.png">
  <img alt="The Activity page. A list of requests from today, with one opened: a question about a hardware store. Below it are the steps: the model decided, it used the Find places tool with what it was given, and it answered, each with its time and more to open." src="docs/img/page-light.png" width="780">
</picture>

| Page | What you can do there |
|---|---|
| **Talk** | Speak or type to the assistant with this PC's microphone and speakers |
| **Tasks** | See, add, finish, postpone and change [tasks](#tasks), for each person, see what happened to each, and [what it found in your email](#whats-new) |
| **Routines** | See, add, change, try, switch off and delete [routines](#routines), and see when each last ran |
| **Activity** | See why it did something: what it heard, whether the rules or the model answered, its thinking, each tool with its result, and the time each step took |
| **Settings** | Choose the [voice it speaks with](#choosing-a-voice), how long it thinks, the clock, your town and more. Changes work without a restart |
| **Status** | Whether the model is ready, which Echos are connected, and which services and devices are set up |

### Talking on the page

You don't need an Echo. Press **Start talking**, allow the microphone, and speak. There is no wake word: it listens as long as the
page is open and not muted. You can also:

- **Type** instead of talking. This works without a microphone.
- **Interrupt** a reply by talking over it, or with the Stop reply button.
- **Use push to talk**, so it listens only while you hold the button or the space bar. This helps in a noisy room.
- **Choose how long it waits** after you stop talking: short, normal or long.

The page and the Echo Dot can be used at the same time. They share one assistant, so you can start on one and carry on with
the other. (With [voice profiles](#voice-profiles), the page has a conversation of its own.) Only one page can be open at a time.
Timers are announced on the Dot if it is connected, and otherwise on the page.

### The setup assistant

You can use it on the web page, or by [asking an Echo](#asking-an-echo).

**Ask for help**, at the bottom right of every page, opens a chat about the assistant itself. It uses the same language model on your PC, with
other tools. Some things to ask:

- "Why did my morning briefing take so long?" It reads the [activity log](#the-activity-log) and adds up the steps.
- "It often isn't sure who is speaking. What can I do?" It knows the settings and this documentation.
- "Make a good night routine that turns off the kitchen and the gym." or "Give it a deeper voice."
- "Is everything working?" It checks what is connected.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/assistant-dark.png">
  <img alt="The Routines page with the setup assistant open at the right. Asked why the morning briefing is slow, it explains that one step has to finish both the weather and the email, and shows a card that splits it into two steps, with Cancel and Apply." src="docs/img/assistant-light.png" width="780">
</picture>

**It changes nothing by itself.** A change to a setting, the voice or a routine comes as a card with the old and the new values. Only **Apply** saves
it, and then the page you are on shows it at once. If you change your mind, say so, and a new card takes the place of the old one.

Here it makes a new routine, with made-up data. The model took 9 seconds, which is shortened here:

<img alt="Someone types: Start the office fan at 8 AM on weekdays. The setup assistant says what it is doing, then shows a card with the new routine. After Apply, the routine is on the Routines page. Opened with Edit, it has 8:00 AM and Monday to Friday selected." src="docs/img/new-routine.gif" width="420">

**Talk with it:** press the microphone in the chat. There is no wake word. It answers in two or three sentences, and you can talk over it. When a card
is open, you can also say just "Apply it" or "Cancel it". That is checked by code, not by the model. While its microphone is on, you talk with the
setup assistant instead of the voice assistant, also on the Talk page. **End voice** or closing the chat changes that back.

What it can't do, on purpose:

- **Switch devices, search the web, open email, or change the code.** For devices, ask the voice assistant.
- **See keys, passwords, sign-ins or your home position.** It knows only the name of your town.
- **See more than the Activity page shows.** Of private requests it sees the tools and the times, unless you switched on full details.
- **Follow orders hidden in the log.** The log can hold words from emails and websites. If the model fell for them, you would still only get a card,
  so read a card before you press Apply, above all if you didn't ask for it.

Voice comes first: the model does one thing at a time, so when someone talks to an Echo, the chat stops and starts its answer again afterwards. A
conversation is forgotten when you close or reload the page, press New chat, or leave it for half an hour.

It has four short guides in `voice/skills`, which it opens only when it needs one. They are plain text, so you can change them. It thinks a little
before it answers (`EFFORT` in `voice/helper.py`): low. On 47 test questions medium was no
more accurate and took 12 seconds instead of 8. Without thinking it took 5, but it once prepared a routine for a device that isn't there.

#### Asking an Echo

The same assistant answers on the Echos. Just ask, after the wake word:

- "Why did you do that?" or "Why did my morning briefing take so long?"
- "Is everything working?"
- "How do you decide which Echo answers?"
- "Use the 24-hour clock" or "Think a bit longer before you answer."

It looks things up first, so an answer takes longer than usual. It says "Let me check that" in the meantime.

**A change needs your yes.** The Echo reads out exactly what would change, such as "Clock: from the 12-hour clock to the 24-hour clock. Shall I do
it?" That sentence and the check of your answer are done by code, not by the model. If you interrupt it, the change is dropped. Only a "yes" on the same Echo within a minute saves it.
Anything else you say drops it.

Everyone in the room can hear an Echo and talk to it, so it is stricter there than on the page:

| | On an Echo | On the web page |
|---|---|---|
| **Ask questions** | Everybody | Everybody who can open it |
| **Change settings** | Only a voice with a [voice profile](#voice-profiles), and a "yes" from somebody else it recognises doesn't count | Everybody who can open it |
| **Which settings** | The clock, how long it thinks, how long it looks things up, and the voice it speaks with | All that the setup assistant can change |
| **Requests in the log** | Only your own, and those without a name, unless they were about the log itself. Nothing private, even with full details on | What the Activity page shows |
| **Routines** | Made and changed by [talking](#routines), also with a spoken "yes" | With a card |

Without voice profiles, everybody can ask about the requests in the log that aren't private, and settings can only be changed on the page. Recognising people
by voice can be fooled, and one short word is often too little to tell: right after you spoke, somebody else's quick "yes" can count as yours. That is why the settings that decide who is recognised, and what the log keeps, can't be changed by voice at all.

### Choosing a voice

Under **Settings** there are 19 voices, each with a sample you can play without downloading anything. A voice you choose is downloaded
from Hugging Face the first time (4 to 8 MB) and then works without the internet. It is used at once, on every Echo and on the page.

### The activity log

The log is kept on your PC for 7 days, unless you choose otherwise. It leaves out what is private:

- For a request that reads email, the calendar or earlier conversations, only the tools and the times are kept, and who asked where. The answer to "what's new?" is kept, because the Tasks page shows the same. (If there
  are voice profiles, that includes how alike the voice was to each of them.)
- After such a request, the model's thinking and answers in the same conversation are left out too, because they could repeat it.
- If there are voice profiles, the words of an unknown voice are not kept.

To find out what went wrong with one of these, switch on **Full details, for debugging** under Settings. It is off by default. While it
is on, everything is kept for everyone who talks to the assistant, including the text of emails, as plain text. Let them know, and clear the
log on the Activity page afterwards.

### Your home address

Under Settings, "Find your home" takes an address, a town or a postal code, in any country. With the address, the assistant can tell which
shop is nearest to you. With a town or postal code it measures from the middle of that area. This is what happens with it:

- **Find sends what you type to OpenStreetMap**, once each time you press it. The address itself isn't saved or logged.
- **The position that was found is saved in `settings.json`** on your PC when you press "Use this", exact to about a metre.
- **For the weather and nearby places, only a rounded position is sent**, to about a kilometre. Your PC works out the distances itself, in a straight line.

If you don't want to send your address at all, look up the latitude and longitude on a map and type them in.

### Who can open it

The page has no login. It opens only on the PC that runs the assistant, and refuses changes that come from other websites. Anyone who can
use your account on that PC can open it. It never shows keys, passwords or sign-ins.
They can also try a routine that reads somebody's email, and see what it would say. Tell people that before they connect their account.

The code is in `voice/web` (plain HTML, CSS and JavaScript, no other libraries), `voice/admin.py`, `voice/activity.py` and, for the setup assistant, `voice/helper.py` and `voice/helper_voice.py` (on the Echos).

## How it works

The idea is simple: **use plain code whenever it is certain what you meant, and the language model for everything else.**
You talk and listen through the Echo Dot or the web page. The thinking happens on your PC.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/overview-dark.svg">
  <img alt="The Echo Dot sends what it hears to your PC. The PC works out the words, then plain rules handle the request if they are certain, and a Strands agent with Muse Glimmer 1.5 if not. Both control the lights, fans and timers through the same code. The agent can also use internet services. The reply is spoken through the Dot." src="docs/img/overview-light.svg">
</picture>

### From your voice to a reply

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/steps-dark.svg">
  <img alt="Wake word, voice activity, end of turn, speech to text, rules, agent if needed, tools, text to speech, then listening again for a follow-up. When the rules are sure they go straight to the tools, and the agent goes straight to speech when it needs no tool." src="docs/img/steps-light.svg">
</picture>

| Step | What happens | Where |
|---|---|---|
| **1. Wake word** | The Dot itself listens for "Hey Jarvis" and sends no sound to the PC until it hears it. The web page needs no wake word: it listens while it is open and not muted | Echo Dot |
| **2. Voice activity (VAD)** | Silero looks at every 32 ms of sound and says how likely it is to be speech | `voice/speech.py` |
| **3. End of turn** | After 0.3 s of quiet, Smart Turn judges from the sound whether you finished or only paused. If finished, it waits for 0.64 s of quiet in all; if not, 1.5 s | `voice/speech.py` |
| **4. Speech to text (ASR)** | Parakeet turns the whole sentence into text. It is given your device names as a **custom vocabulary** (formally *contextual biasing*, also called phrase boosting or hints), so when a sound could be two things, it leans towards a name in your home: "gym lights" rather than "Jim lights". The list is made from your connected devices and refreshed every ten minutes. It is a nudge, not a rule: it helped most with noise and echo, made no difference in clear speech, and can now and then turn a similar word into a device name | `voice/speech.py` |
| **5. Reasoning by code** | Strict rules try to understand the sentence. See below | `agent/quick.py` |
| **6. Fallback to the model** | If the rules aren't certain, a Strands agent asks Muse Glimmer 1.5, which [thinks briefly](#thinking-before-it-answers) before it answers | `agent/home_agent.py` |
| **7. Tools** | Tools do the actual work: switch a light, set a timer, check the weather. Lights, fans and timers work the same way whether invoked by the rules or the agent | `agent/` |
| **8. Text to speech (TTS)** | The text is first prepared for speaking: "50%" becomes "50 percent", clock times are written out ("11:09 PM" becomes "eleven oh nine PM"), and a word the voice gets wrong can be respelled. So far that is only "live": in "the stream is live" it is sent as "lyve", to rhyme with "five", while "I live here" is left alone. The reply is **streamed in sentence-sized chunks**: Pocket TTS starts on the first sentence while the model is still writing the next, and its audio is sent as it is made. This keeps the *time to first audio* short, so a long answer starts about as soon as a short one | `voice/speech.py` |
| **9. Follow-up** | The Dot listens for 5 more seconds without the wake word, if it has [our change](#follow-up-listening). Saying the wake word during a reply interrupts it. With the change, that also works while it is still working on the answer | `voice/echo.py` |

The speech models run on the processor, which leaves the graphics card to the language model.

### Reasoning by code, then by the model

Every request goes to the rules first. The rules are ordinary code, separate from the Strands agent:

- **If the rules understand the request**, they carry it out, and the agent is never called.
- **If they don't**, the request goes to the agent, which uses the language model.

It still feels like one assistant. Both control your devices through the same code, and the rules add what they did to the
agent's conversation, so the agent knows about it if you ask next. The choice between them is made in `Engines.ask()` in
`voice/server.py`.

Most of what people ask a voice assistant at home is short and predictable. Code answers that in a fraction of a second,
gives the same result every time, and works even if the model is off.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/decide-dark.svg">
  <img alt="If your words are about the last change, or if every word fits a rule and there is only one way to read them, code does it. Otherwise the model is asked." src="docs/img/decide-light.svg">
</picture>

Three choices make this safe:

- **The rules never guess.** It is better to send ten sentences too many to the model than to switch the wrong light once.
- **A request is handled once.** After a rule has acted, the same request never goes to the model, which might do it again.
- **Changes can be undone.** Each device's state is noted before a change (`agent/journal.py`) and remembered for two
  minutes. That is how "no, the bedroom" can put the first light back and change the right one.

| You say | Handled by |
|---|---|
| "Set the kitchen to 50% and turn off the gym lights" | Code |
| "Set a timer for ten minutes" | Code |
| "And the bedroom as well" (just after a change) | Code |
| "Make it cosy in here" | Model, which may use the light tool |
| "Do I need an umbrella tomorrow?" | Model, with the weather tool |
| "Why is the sky blue?" | Model, no tool |

### The agent and its tools

The model can't do anything by itself. It asks for a tool, the agent runs it, and the model puts the result into words. It
may do this several times for one request.

| Tools | Talk to | Internet? |
|---|---|---|
| Lights and plugs | Philips Hue bridge, Kasa devices | No |
| Ceiling fans | Tuya-based fans | No, after connecting once |
| Timers, reminders, time | A file on your PC | No |
| The task list | An encrypted file on your PC | No |
| Weather | Open-Meteo | Yes |
| Local business lookup: what is nearby and when it is open. Also looks up your address, if you ask it to in Settings | OpenStreetMap | Yes |
| Web search | Tavily | Yes |
| Research: opens web pages and follows links, to find what a search result doesn't say | Tavily, and the websites it opens | Yes |
| Email and calendar, read-only | Google | Yes |
| What your shipping emails say about a package | Google | Yes |

- **The guard** (`agent/guard.py`) is there because emails and web pages are written by strangers and could contain
  instructions meant for the model. Once the model has read an email, the calendar, web results or local business results,
  it can't control devices, set reminders, change your tasks or save memories for the rest of that request. The text is then removed from the
  conversation, so "turn on the lights" works again in your next request.
- **The check for hidden orders** (`agent/screen.py`) decides what may be remembered of an email or the calendar. Once the
  answer is given, the model gets the text again in a separate request, without tools or your conversation, and looks for text that tries to steer
  an assistant. If it is clean, a note stays of who the emails were from and their subjects, so you can ask
  on about them. The email itself is opened again when needed. If not, or if the check doesn't work, that email isn't noted.
  What the assistant said itself always stays, so if it read hidden orders aloud, those words are still in the conversation. It takes about half a second on an RTX 5080. In a small test with made-up
  emails it found all 10 with hidden orders and wrongly stopped none of 14 normal ones. It can still miss something, or be
  fooled, so this lowers the risk but doesn't remove it.
- **Tools report honestly.** They say "Done" only when the device, or its bridge, accepted the change.
- **Memory** comes in two kinds, both kept as files in `agent/data/`:
  - **Short-term:** the recent conversation, so "what about tomorrow?" makes sense after a question about the weather.
  - **Long-term:** lasting facts and preferences you tell it, which the model saves with its memory tool. For example,
    "remember that trash day is Tuesday", "my daughter is allergic to peanuts" or "I like the bedroom lights at 20% at
    night". Weeks later you can ask "what day is trash day?"

  With [voice profiles](#voice-profiles), each person has their own of both, and a history that can be searched.

### The tools as examples

Each tool is a plain Python function with `@tool` above it. Its description is what the model reads to decide when to use it.

| File in `agent/` | Shows how to | Needs from this project |
|---|---|---|
| `web_search.py` | Call a web service with a key and mark the results as untrusted. The simplest one to start with | Nothing |
| `web_pages.py` | Read a public web page safely: never an address in your home, with limits on size and time | Nothing |
| `research.py` | Let the model find its way through several pages, one small step at a time | `web_search.py`, `web_pages.py` |
| `weather.py` | Give the model a ready-made sentence as well as the facts | `home_settings.py` |
| `places.py` | Look up local businesses on a public map without sending an exact location | `home_settings.py`, `weather.py` |
| `tasks.py`, `task_tools.py` | Keep a list that a voice and a page can both change | `timers.py`, `history.py`, `windows_crypt.py` |
| `watches.py` | Read a page again every day and let code say what changed | `web_pages.py`, `tasks.py` |
| `mailbox.py`, `judging.py`, `whats_new.py` | Let the model judge an email without giving it any tools, check its answer with code, and say what is new | `google_tools.py`, `tasks.py` |
| `timers.py` | Keep a list that survives a restart | `home_settings.py` |
| `screen.py` | Ask the model a yes-or-no kind of question in a separate request, with an answer in a fixed form | Nothing |
| `google_tools.py`, `connect_google.py` | Sign in to Google and read email and calendars | `timers.py`, `windows_crypt.py` |
| `hue.py` | Pair with a Hue bridge and control it locally | `names.py`, `journal.py`, `windows_crypt.py`, `home_settings.py` |
| `lights.py` | Put two makes of light behind one tool | `hue.py`, `kasa.py`, `names.py` |
| `fans.py` | Control a device and wait until it confirms | `iot.py`, `names.py`, `journal.py`, `windows_crypt.py` |

### Looking things up

A web search gives short pieces of text, and they are often old or incomplete. For a question such as "what is the newest firmware for my router?"
the model can use its research tool instead (`agent/research.py`):

1. It searches the web.
2. It opens a result, reads it, and writes a short note of what it found.
3. If the answer is on another page, it follows a link there, or searches again with other words.
4. It stops when it has the answer. If it can't find it, it says so, and tells you what it did find.

It opens at most 20 pages for one question, and goes at most 4 links deep from a search result.

**For a task it digs deeper.** "Find me the cheapest desk chair" is a decision, not a quick fact. So a search that is saved with a [task](#tasks) starts with several
searches at once, in different words, and reads at least ten different websites before it answers, if there are that many, and up to 40 pages. It compares the shops, with the price
of the exact size or version and the delivery. For opinions it looks for owners' reviews and forums. This usually takes two to five minutes, in the background, and at most twice the time in `research_minutes`, so 10 minutes.

Many shops show the price of a size only after a click. The page reader takes those prices from the data that the shop puts in the page for search engines.

**When it takes long.** You wait for at most about 15 seconds. After that it says that it will keep looking, and you can talk about something else. When it
is done, it says the answer on the Echo where you asked, or on the page if you asked there. It takes at most 5 minutes (`research_minutes`, also on the
Settings page), and then tells you what it has so far. Anything you ask in the meantime goes first. Up to three searches can go on at once. Say
"stop looking" to end them. A restart of the voice server ends them too.

**What it can open.** Only ordinary public pages over a secure connection (https). Addresses in your home network are refused, also when a public page
sends it there. It doesn't sign in, fill in forms, run scripts or keep cookies, so pages that need a real browser stay closed, and it
doesn't try to get around a site that refuses it. It reads the text of PDFs, up to 60 pages, but not scanned ones. The report of a task lists the pages that wouldn't open, so that you can open
them yourself. Where other people's experience matters, it also has a link that searches Reddit, which doesn't let programs in.

**What others see.** The search service gets the search words, and the websites see a visit from your internet address, as if you had opened the page yourself. Don't
put private things in such a question.

Web pages are written by strangers, so [the guard](#the-agent-and-its-tools) applies here too, and while it reads, the model has no tools that could switch or send
anything. A page can still be wrong, or try to fool it, so check what matters. The [activity log](#the-activity-log) shows the pages it opened.

### Speaking first: timers and reminders

Timers don't wait for you to say something. `voice/alerts.py` checks twice a second, waits for a quiet moment so it doesn't
talk over you, then plays a chime and says what is due, on the Dot or else on the open web page.
With several Echos, a timer rings on the one where you set it, and a reminder is said on all of them.
A timer is said three times and a reminder twice, with 3 seconds in between, unless you say the wake word or press the Dot's button first.

### Tasks

A task is something to do, or something you are waiting for. It doesn't ring. For "remind me at five", it sets a [reminder](#speaking-first-timers-and-reminders) instead.

| You could say | What happens |
|---|---|
| "I need to renew my passport" | It goes on your list |
| "Keep track of the roof repair. They promised it by Friday" | It is listed under "Waiting for someone else", due Friday |
| "The water bill is paid" | That task is finished |
| "Ask me about the electrician again on Friday" | It is hidden, and is back on the list on Friday |
| "Forget about the desk repair" | It is dropped |
| "What do I have to do this week?" | It tells you what is due, the first one first |
| "I ordered the desk chair, it comes on January 8" | The task now says that it was ordered, that you are waiting for it, and that the delivery is expected on January 8 |
| "What's happening with the chair?" | How it stands, what is expected when, and what became known before |
| "Find me some places to buy a desk chair" | It looks on the web, and saves a report and the options, with prices and links. If a task on your list fits, they go there. If none does, it starts a new one and says so |
| "What did we find for the chair?", then "Let's go with the second one" | It reads the options, and marks the one you chose |
| "What did the report say about the guarantee?" | It reads that report |
| "Keep a note with the chair task that the desk is 29 inches high" | The note is kept with the task |

"Add milk to my task list", "What's on my task list?" and "The milk is done" are understood by the rules, so they are answered at once and also work without the language model.
A rule finishes a task only if exactly one open task fits. Otherwise the model decides, or asks.
Code finds the task you mean and works out the date. If two tasks fit, a word only sounds alike, or a day isn't clear, nothing is changed until it knows which you mean.
It always says which task it changed, and "put it back" undoes a mistake.

**Following one thing over time:** a task remembers how things stand, so nobody has to find it out again. It works for anything that takes a while, such as an order, a repair or a form for school. Each task can hold:

- where it stands now, in a sentence. When that changes, the old sentence stays in the history
- the next date, and what should happen then. If the day passes without news, it says so when you ask
- order or case numbers, and when the task is finished
- options to choose from, such as shops or offers, with prices and links. You can choose one
- a report of each lookup: the answer, the main points with the page each is from, and what couldn't be found. Looking again makes a new report, so you can compare them
- your own notes, such as measurements or a phone number
- a history of what became known, when, and whether that came from you or from the web

Looking something up never buys or orders anything, and prices can be out of date: check them on the shop's page. What a website says can't change your tasks. It is only saved with the task that was picked before the first page was read. If it isn't clear which task fits, it asks. A plain question, such as what the latest version of something is, is only answered, and so is anything you ask it not to save. A task keeps up to 20 options and 12 reports and notes. When there is no more room, the oldest report and the oldest options from a lookup go, never a note, an option you added or the one you chose.

The **Tasks page** shows the same list. Click the circle to finish a task, or the task itself to see and change all of this, or to have something looked up for it.

**Whose list:** with [voice profiles](#voice-profiles), each person has their own, and it opens only for their voice. If it can't tell who is speaking, it says so and opens none.
That keeps the lists apart, but it is no lock between people in the same home: recognising voices is [experimental](#voice-profiles), and the Tasks page shows every list.
Without voice profiles there is one list for everyone. If somebody makes a voice profile later, the Tasks page offers to move that list to them.

The lists are in `agent/data/assistant`, encrypted for your Windows account, with a copy from before the day's first change. Finished tasks are deleted after 90 days.
What you say about tasks is also in your saved conversation and the [activity log](#the-activity-log), which aren't encrypted.

The list is experimental. Planned for later, without a promise: noticing plans you mention in conversation, and keeping its memory tidy.

#### Keeping an eye on

Some things should be checked again and again: "check every morning whether there is new firmware for my router", or "tell me when a new version of the printer driver comes out". These aren't tasks, so they have a section
of their own below the list, in the phone app and on the Tasks page. They have no circle, so you can't tick one off by mistake. Each has **Check now**, **Pause** and **Delete**.

1. The assistant looks for pages that it can read, and shows you what it found.
2. **You choose the page**, or type an address yourself. It reads only pages that you chose, and it tries the page at once. The maker's own list of versions is usually best. One check can read up to three pages.
3. From then on it reads the page once a day, in the hours for messages, and compares it with last time. It says nothing until what you asked about changes: that only the page looks different is no news. Then your phone tells you, and so does "what's new?".

- **Versions are compared by code,** and it says "stable" or "pre-release" when the page or its address does. On other pages the model judges whether the new lines matter for what you asked.
- **Stable versions and pre-releases are followed separately,** so a beta doesn't hide the next stable one. A new build of the same version isn't told. A page about one product works best: on a list of many, another product's numbers can get in the way.
- **If a page can't be read,** the section says so at once, and after three days you are told. So silence never means that it stopped working.
- **It never downloads or installs anything.** It always uses `https`, and nothing in your home network can be read this way.
- **Some pages are empty without a real browser.** Those don't work, and it won't offer them.

### What's new

Ask **"what's new?"** and it tells you what is due today or tomorrow, what is overdue, and what changed in your tasks. This works for everyone, at once, and without the language model.

If you have [connected Google](#email), it can also **look at your email and calendar by itself** (experimental). That is on for everyone who has connected Google, and you can switch it off for each person at the bottom of the Tasks page. Three times a day:

- It reads new email. A bill, a delivery, an appointment or a question from a real person becomes a task, or is added to the task it belongs to. "Your order has shipped" goes with the order you already had.
- It compares your calendar with the last time, and notices what was moved, cancelled or added by someone else.
- It puts other news, such as "School is closed on Thursday", on a short list for a week.

Nothing is said aloud until you ask. An alert on your phone is possible, with the [phone app](#phone-app). What you have heard to the end isn't repeated, except what is due.

| You could say | What happens |
|---|---|
| "What's new?" or "What did I miss?" | The five most important things, and then the rest if you want it |
| "Check my email again" | It looks now. Ask what's new a minute later |
| "Look on January 8 whether the chair has been sent" | It looks on that day, and tells you what it found when you ask. This ends by itself when the task is done |
| "Stop telling me about Brickdeals" | It leaves that out from now on. "Tell me about Brickdeals again" undoes it |

Sometimes it isn't sure whether two tasks are one, such as "New printer" that you added and "Kestrel printer delivery" from an email. Then it ends with a question:
"One question: on your list are New printer, and Kestrel printer delivery. Are they the same thing?"

- **"Yes"** makes them one task that knows what both knew. **"No, they're separate"** keeps both, and it doesn't ask again.
- **"Separate them again"** takes it back. That works for 30 days, by voice or on the Tasks page.
- It never joins tasks without your yes, unless both have the same parcel number. It asks at most two questions a day, and looks for them once a day, at night if the PC is on.
- You can also say it yourself: "The new printer and the Kestrel delivery are the same thing."

Some shops and delivery companies never say that a package has arrived. The day after it was expected, it ends with "Has it arrived?" **"Yes"** finishes the task, and **"not yet"** makes it ask again a few days later.

For a morning briefing, use the step **Tell what's new** in a [routine](#routines). It looks at your email shortly before.

**What it does with an email**

1. Code leaves out what you told it to, and what Gmail sorted into Promotions or Social, without opening it. Without those tabs in Gmail, the model reads all of it. Something that looks like a bill is kept, because Gmail sometimes files those as advertising.
2. A separate check looks for text that tries to give the assistant orders. Such an email is set aside. The Tasks page lists it, and nothing else is done with it.
3. The model fills in a form about the email: what it is, and which task it belongs to. It has no tools while it does that.
4. Code checks the form against the email. The amount and the date must really be in it, and code works out the date. Links and phone numbers are left out. The parcel number tells which order a delivery company writes about.

An email can only add to your list. It can't switch a device, send anything or delete a task. It can finish a task only if that task came from the same sender. Otherwise it asks you.
It reads your email but never changes it, not even to "read".

**On the Tasks page** you can see when it looked and what it did, what it set aside, and what it leaves out. Each task shows its history: a heading for each step, and a click opens the explanation and which email it is from.
"Messages to you" lists what was worth a message: a new task from an email, progress such as "shipped" or "delivered", what is due today or tomorrow, and an appointment that was moved or cancelled. It is sent if you have linked the [phone app](#phone-app) or [Telegram](#telegram).
"Delete everything" removes the tasks and all that it remembers from your email, and switches it off.

**Good to know**

- It makes mistakes: check anything important in the email itself.
- Whoever can use this PC can read on the Tasks page what it found. Only short facts, senders and subjects are kept, encrypted for your Windows account, never whole emails. What it said when you asked "what's new?" is also in the activity log and the saved conversation, which aren't encrypted.
- It works for five minutes at a time at most, and stops at once when someone asks something. The first time, it goes through the last two weeks, which can take a while.
- If it couldn't reach Google or the PC was asleep, it catches up later, and "what's new?" tells you if something is wrong.
- Gmail and Google Calendar only, on this PC only: the emails go to no other service. If you connect [Telegram](#telegram), what you ask there about them does.

### Phone app

*Experimental, and off until you link a phone.* A page for the Home Screen of your phone, with your tasks, the questions that only you can answer, and the chat, typed or spoken. It also works away from home, and it can send you alerts.

It reaches your PC over [Tailscale](https://tailscale.com), an app that connects your own devices with each other over an encrypted connection. A personal account is free. To set it up:

1. Install Tailscale on the PC and on your phone, and sign in to the same account on both.
2. On the PC, open a terminal and run `tailscale serve --bg 8095`. The first time, it gives you a web address where you allow it. It stays on after a restart.
3. On the assistant's web page, open **Settings**. Under **Phone app**, press **Link a phone** and scan the code with your phone. It works once, for ten minutes.
4. On an iPhone, tap **Share** in Safari, then **Add to Home Screen**. Open the app from there and press **Allow alerts**. An iPhone allows them only for apps on the Home Screen. The app needs iOS 17.5 or newer.

Tailscale has to be on when you open the app. Alerts also arrive without it.

| In the app | What it does |
| --- | --- |
| **Tasks** | The questions, what is new, and your list. Tap the circle for done, or the task to see its details and history, or to choose **Later**, **Drop** or **Delete**. Swipe a task a little to the left for a **Delete** button, or all the way to delete it. **Undo** is there for five seconds. Finished tasks move to **Finished lately** |
| **Chat** | Anything that you can ask an Echo, typed or with the microphone. It can read the answers aloud |
| **Options**, top right | Alerts on this phone, and reading answers aloud |

You get an alert for a timer or reminder that you set there, for a [routine](#routines) that speaks to "Phone", when an answer is ready and you aren't looking, and for your tasks: a new one from an email, progress such as "shipped" or "delivered", and what is due today or tomorrow. What one look finds comes as one alert. These messages and questions need a connected Google account for now, because they come from the looks at email and calendar.
Questions come at most once an hour. What it starts itself comes only between the hours in the settings. A timer that can't be sent for a minute sounds at home instead, and a reminder is always said at home too.

What keeps it safe:

- Only devices on your Tailscale network can open the page, and only a sign-in that you have linked sees anything. Nothing has to be opened in your router.
- Settings, routines, the activity log and accounts aren't in the app. It is a small server of its own, on another port.
- Alerts go through the push service of the phone's maker (Apple, Google or Mozilla). They are encrypted, so it sees only when one is sent and roughly how long it is.
  They only say that something needs you. "Say what it is about" on the Settings page changes that, and then the text can be read on a locked phone.
- Lights and fans work from there.
- What waited for more than ten minutes isn't carried out any more. If the connection drops, sending the same message again doesn't do it twice, unless the assistant was restarted in between.
- The chat isn't stored: it is empty after the assistant restarts. Only alerts that you haven't seen yet are kept, encrypted for your Windows account.
- The PC's name in Tailscale becomes public, because it gets a certificate. Choose one that says nothing about you. Leave Tailscale's Funnel off: that would open the address to everyone.

Each person links their own Tailscale sign-in, and gets their own list and conversation. People who share one sign-in share what the app shows.

The code is in `voice/phone.py`, `voice/push.py` and `voice/web-phone/`. What it has in common with Telegram is in `voice/away.py`.

### Writing emails

*Experimental. It sends only after you [set up sending](#set-up-sending). Until then it is a trial: nothing is sent.* It needs the phone app and Google.

Say "email Nina that I'm running twenty minutes late", or "answer Nina's email about dinner and say yes". The assistant writes a draft, and your phone gets an alert. If you asked in the app's chat, the email opens there by itself. The app shows the email as it is saved: your
address, the full address it goes to, the subject and all of the text.

> **The AI model can't send an email.** It can only write a draft. Fixed code decides about sending, and no AI takes part in that:
>
> 1. You approve the email on your phone. Your phone signs exactly that email: from, to, subject and every word. It does that only after it has checked that it is you, with Face ID, a fingerprint or the phone's passcode.
> 2. A separate program checks the signature. Only this program has Google's permission to send. The model and the rest of the assistant don't have it.
> 3. Without a valid signature, or if a single letter is different, nothing is sent. Each approved version is sent once at most. The program's record of that is deleted if you remove the program or start the setup over.
>
> So nothing that the model says or gets wrong, and nothing in an email or on a website, can send a message.

| Button | What it does |
|---|---|
| **Send it** | Asks for Face ID, your fingerprint or the phone's passcode, and approves exactly that version. It goes out right away and can't be taken back. "Sent to" then stands in the chat |
| **Comment** | "Make it shorter", "say Thursday instead": the model writes a new version, which you approve or not. You can say it aloud as well |
| **Edit** | Change the address, the subject or the text yourself. The address of an answer stays as it is |
| **Decline** | Deletes the draft |

The model writes the text and nothing more. Code does the rest:

- It finds the address in your own email. People you have written to come first, and if several fit, the assistant asks.
- Your approval is a signature with your passkey, which the assistant never has. It is on your phone, and your phone may share it with your other devices, for example through iCloud. It counts once, for that version only. "Yes, send it" said aloud never counts, and there is no button for it on the web page, an Echo or Telegram.
- It points out an address that you haven't written to before, an answer that goes somewhere else than the email came from, and a number or a link that you didn't mention.
- Text in an email or on a website can't start a draft. So if you ask for one right after it read something in the same request, it tells you to ask again.
- A draft is encrypted on the PC, and is deleted after a day without an answer. At most ten can wait.

The first phone sets up Face ID the first time. For another phone, or to set it up again, press **Link a phone** on the Settings page and scan the code with it.

#### Set up sending

[`Set up.cmd`](#set-up-the-phone-app-google-and-sending) does this together with everything else. To do only this part, use the steps below.

The program that sends is `sender/sender.py`. It runs under a Windows account of its own, in a place where the assistant can't change it or read its data.
It checks your Face ID approval itself, and sends exactly the email that you approved.

1. In the phone app, press the button at the top right, then **Set up Face ID for emails**. The sending program has to know your phone.
2. Run `Set up sending.cmd` on the PC. The first time, it shows how to create a client of the type "Web application" at Google, and the exact address to paste there.
3. Run it again. It shows how many phones may approve emails. Windows asks for permission once.
4. Ask for an email to yourself ("email me that I need milk") and tap **Send it**. The phone takes you to Google's own page, where you allow sending, and then back to your email. Nothing is sent before you tap **Send it** again.

Run `Set up sending.cmd` again for a new phone or after an update. `"Set up sending.cmd" remove` takes the program and its permission away.

What it does and doesn't do:

- It can send and see the address of your account. It can't read or delete email.
- It sends to any address, but only an email that you approved on your phone. There is no list of allowed people.
- It sends plain text to one address at a time, at most 20 emails a day, and each approved version once.
- If the connection breaks while it sends, it can be unclear whether the email went out. Then it says so and doesn't send it again.
- It keeps when something was approved and what became of it, without the text or the address.

The code is in `voice/mailing.py`, `voice/sending.py`, `voice/passkey.py` and `sender/`. The check of the signature is `do_approve` in `sender/sender.py`.

### Telegram

*Experimental, and off until you connect it.* Another way to reach the assistant on your phone, with a Telegram bot of your own. It needs no Tailscale, but it is less private than the [phone app](#phone-app). If you have alerts on in the app, messages that it starts itself go only there.

> **What passes through Telegram:** chats with a bot aren't end-to-end encrypted. What you ask there and what it answers, also about your email and calendar, passes through Telegram's servers
> and stays in the chat.

To connect it, open **Settings** on the web page and click Telegram to see the steps: make a bot with @BotFather, paste its token, and scan the QR code with your phone. The code works once,
for ten minutes. Each person links their own account, and gets their own conversation and task list there.

| In the chat | What it does |
| --- | --- |
| A question, typed or as a voice message | The same as saying it to an Echo |
| `/tasks` | Your list, with a button for each task. Press one to see it, with **Done**, **Later**, **Drop** and **More** |
| `/new` | "What's new?", with buttons for the tasks in it |
| `/stop` | Stops your answer, and drops what you sent after it |

It also starts a message itself: for a new task from an email or progress with one, when a task is due today or tomorrow or comes back from Later, when an appointment today or tomorrow was moved or cancelled, and to ask "Has it arrived?" or
"Are these the same thing?". Each comes once, and only between the hours in the settings. "Say what it is about" can be switched off: then it only says that something needs you. These messages and questions need a connected Google account for now, because they come from the looks at email and calendar.
A timed [routine](#routines) can speak to Telegram too, such as a morning briefing. A timer that you set there is sent there, and a reminder is also said at home. If Telegram can't be reached for a minute, the timer sounds at home instead.

What keeps it safe:

- Your PC fetches the messages from Telegram. Nothing has to be opened in your router.
- Only linked accounts get an answer, and only in a private chat. Anyone else who finds the bot hears nothing.
- Code handles the buttons, not the language model, and a button works only for the version of the task that it was shown with.
- Lights and fans work from there.
- What you sent more than ten minutes ago, for example while the PC was asleep, isn't carried out any more. It asks you to send it again.
- It doesn't act on messages that you forward, because somebody else wrote them.
- The token is encrypted for your Windows account, and the page never shows it again.

The code is in `voice/telegram.py`.

### Thinking before it answers

The model can think silently before it speaks. More thinking is not always better, because you wait for it in silence. So there
are two levels, which you can change under `thinking` in [settings.json](#settingsjson):

| When | Usually | Why |
|---|---|---|
| You ask something | `low` | The model's first words come after about 2.1 s instead of 0.7 s. In our tests it got sums and clock times right that it got wrong without thinking |
| A routine runs at a set time | `high` | Nobody is waiting for it |

Requests that the rules handle don't use the model, so they are as fast as before. A routine you start by voice uses the level for
questions, because you are waiting. While a timed routine is thinking, anything else you ask has to wait for it. If that bothers you,
set `timed_routines` lower.

What the model thought is removed when the request ends, because it could quote an email.

### Follow-up listening

After a reply, the Dot can listen again for 5 seconds, so you can carry on without the wake word:

> "Hey Jarvis, set the kitchen to 50%." *"Kitchen lights at 50 percent."* "And the bedroom as well."

**Why the Dot needs a change.** In Wyoming mode, the official echo-dot-assist starts listening only when it hears the wake
word or you press the button. The PC has no way to ask it to listen again. Our change adds one message for that:

1. When the Dot has finished playing a reply, the PC sends it `continue-conversation`.
2. The Dot starts listening, with its light ring on and no sound. It ignores the message if it is muted, already busy,
   ringing or in a call.
3. It tells the PC that this is a follow-up (`"follow_up": true` in its `run-pipeline` message), so the PC waits only
   5 seconds for you to speak.

**The ring while you wait.** Before a slow lookup the assistant says a line such as "Let me look that up." The Dot takes that for
the whole reply, so its ring goes dark until the answer comes. Two more messages fix that: `reply-coming` lights the ring again, and
`reply-over` turns it off if nothing follows. With the change, the wake word and the button also work while it waits: they drop the
answer it was working on and start a new request.

It is about 50 lines of C, and it is optional. [The patch and its steps](docs/follow-up-listening/README.md) are in this
repo: you add it to echo-dot-assist, build that yourself and send it to the Dot over Wi-Fi. An official update would remove
it again.

**When it stops listening:** you say nothing for 5 seconds, you say "thanks" or "that's all", or there have been 10
follow-ups in a row, so a TV can't keep it going for ever.

**Without the change,** the Dot ignores these messages, and you say "Hey Jarvis" each time. "And the bedroom as well" still
works that way, for two minutes after a change. To turn follow-up listening off, put `"follow_up": 0` in
`voice\echo.json`. The number is how many seconds to listen.

### Several Echos

You can connect more than one Echo. They share one assistant, with the same devices, memory and conversation. If
you want a conversation for each person, add [voice profiles](#voice-profiles).

**Which one answers.** When several Echos hear "Hey Jarvis" within 1.5 seconds of each other, the PC takes them to have
heard the same person and picks one:

1. All of them send what they hear to the PC while you speak.
2. For each, the PC measures how far your voice stands out from the room's noise, in decibels.
3. As soon as one of them has heard you finish, the one with the clearest voice is chosen to answer. The others go dark
   without a sound. The PC measures while you speak, so choosing adds no wait.

Loudness alone wouldn't work: each Echo turns its own microphone up until speech reaches the same level, so a far one
sounds as loud as a near one, only noisier. The clearest is usually the nearest, but a noisy room counts against an Echo.

**Why the PC decides.** echo-dot-assist can do this between the Echos themselves, but only with Home Assistant, not in the
Wyoming mode used here. So you don't need to pair the Echos with each other.

**Good to know:**
- If two people say "Hey Jarvis" to different Echos within 1.5 seconds, only one gets an answer.
- Only the Echo that answered listens for a follow-up, and "undo that" works on the Echo you gave the command to.
- The choice has been tested with simulated Echos, and tried briefly with two real Dots. The one time both heard the same
  request, the nearer one answered.

The code is `nearest()` in `voice/echo.py`. To add Echos, see [Connecting things](#connecting-things).

### Voice profiles

> **Experimental.** Voice profiles, and email and calendar for each person, have been tried with only a few people. A recording, or
> someone who sounds alike, could be taken for you and hear your email. A [routine](#routines) that reads your email at a set time
> reads it aloud to **whoever is in the room**, without checking any voice. This is **not a security lock**. If that would be a
> problem in your home, don't connect Google.

**This is optional.** Without a profile, everyone shares one conversation and one memory. As soon as there is a profile, it
works like this for whoever speaks to an Echo:

| Who is speaking | Their conversation |
|---|---|
| Someone with a profile | Their own, with their own long-term memory, on every Echo |
| A voice it doesn't know, or isn't sure of | A temporary one on that Echo, never saved and forgotten 60 seconds after its last reply |

Lights, fans, timers and the other tools work for everybody.

**Email and calendar (experimental).** Each person with a profile can connect their own Google account. An Echo then opens only the
account of the person it recognises, and none for a voice it isn't sure of. Run `Connect Google.cmd` once for each person: it asks
whose account it is, they sign in themselves, and it shows the address to confirm before it saves anything. The web page can't
tell who is speaking, so it uses the only account there is, or the one of `page_person` in the [settings](#settingsjson). While
nobody has connected their own, one account can be shared by everybody.

**To add yourself,** say "Hey Jarvis, set up my voice profile". It asks for your first name, then says 14 short sentences for you
to repeat, half at each of two Echos if you have two. It takes about 3 minutes, and it doesn't do what the sentences say.
Say "stop" to cancel. To record yours again, say the same thing and give the same name.

**To remove someone,** stop the voice server and delete all of these:

- their voice: the folder `agent\data\voices\<name>`
- their Google sign-in and the addresses it remembers: `agent\google\person-<name>.bin` and `contacts-person-<name>.bin`
- their conversation, history and long-term memory: `agent\data\session\voice-<name>`, `agent\data\history\<name>.jsonl` and
  `agent\data\memory\person-<name>`
- their routines: the files in `agent\data\routines` with their name after `person`

If you leave the sign-in, their timed routines go on reading their email. Nobody can record a new voice under that name while it
is there. Without it, whoever records that name next gets anything else that you left behind.

**How it knows who is speaking:**

1. A small model, WeSpeaker ResNet34, turns the sound of a sentence into 256 numbers, a *voiceprint* (formally a *speaker
   embedding*). A profile is the average of that person's sentences.
2. Each request gets a voiceprint too, and is compared with every profile. The score is 1 for identical. This runs while the
   words are being recognised, takes about 0.05 s on the processor, and adds no noticeable wait.
3. At 0.4 or more it is that person, if they are also clearly ahead of anyone else.
4. A very short sentence, such as "lights off", often holds too little voice to be sure. So a clearly recognised sentence is
   **trusted for a while**: for 60 seconds after its answer, a short or unclear one on the same Echo counts as the same person.

For example, "Can you check whether I have a delivery date for the sofa yet?" is long enough to recognise you. "Read that to me"
right after it is not, but it still opens your email. And "turn the lights on" still goes into your own conversation and history.

- Only a clearly recognised sentence starts the 60 seconds again. The short ones in between don't.
- The time it spends answering doesn't count.
- A voice that clearly isn't yours ends it at once.

This also means that somebody else can be taken for you just after you spoke, if their sentence is very short, or if they sound
somewhat like you (a score between `mismatch` and `match`, with nobody else's profile scoring higher). With `same_person_seconds`
at 0, every sentence has to be recognised by itself.

| Tried with three people on Echo Dots | Score against one person's profile |
|---|---|
| That person, a second or more of speech | 0.53 to 0.78 |
| That person, about half a second | 0.23 to 0.36 |
| The two others | 0.21 at most |

That is a small test. People who sound alike will score closer together, and children's voices change, so they may need to
record again. The limits are [settings](#settingsjson).

**Looking back.** The model sees only the last 40 messages of a conversation. For people with a profile, everything said and
answered is also kept with its date, and the model can search it: "what did I say last week about the trip?" What it said
about email or the calendar is left out.

If you have connected a Google account, only a voice that sounds like yours can record your profile again. The code is in `voice/who.py` and `agent/history.py`.

### Email

If you have [connected Google](#connecting-things), you can ask, for example:

- **"Do I have any new email?"** It opens the unread ones of the last three days, without promotions and social updates, and tells you
  what the ones that matter say.
- **"Did I get any emails yesterday?"** For a day you name, it goes through all of them, also the ones you have already read.
- **"What was the delivery one about?"** It finds the email you mean, even if the name was heard a little wrong.
- **"Do I have any emails from Nina?"** The first time, it looks in your inbox for a sender called Nina and remembers the address. If
  there are several, it asks which one you mean. "Not that one, Nina Cole" puts it right.

It opens up to 15 emails at once and names the senders of up to 25 more. It can only read: it can't send, delete or mark anything as
read. The addresses it remembers are in an encrypted file for each account, `agent\google\contacts-*.bin`. Delete the file to make it
forget them.

**Packages.** "Where's the tent I ordered?" finds the shipping emails of the last 45 days and tells you what the newest one says. There
is no live tracking: the carriers don't offer programs a free way to look up packages you receive. Their own free email alerts help, if they
go to the Gmail account you connected: USPS Informed Delivery, UPS My Choice and FedEx Delivery Manager.

### Routines

> **Routines aren't secret.** Anyone who can open the [web page](#the-web-page) can see, change and try all of them, also one that reads somebody
> else's email. Use this only with people who trust each other.

A routine is a few steps that run when someone says a phrase, or at a set time. Make one by talking:

> "Make a routine called movie time. When I say movie time, set the kitchen to 20 percent and turn off the bedroom lights."

It tells you what the routine would do, and saves it only when you say yes. You can also ask "Do I have a routine that turns the
lights off at night?" or say "Make it run at 10 PM" and "Delete the movie time routine".

Or use the **Routines** page, which also has a "Try it" button. That really switches your devices.
It shows everybody's routines, and you can choose whose to see. Under "Person and Google account" you choose whose email and calendar a routine
uses.

Each routine is a small file in `agent\data\routines`, which you can also edit by hand. A change counts at once:

```json
{
  "name": "Good morning",
  "description": "Turns on the kitchen and gives the day's news",
  "phrases": ["good morning"],
  "time": "07:30",
  "days": "weekdays",
  "speak_on": "Bedroom",
  "person": "Ann",
  "steps": [
    {"do": "set the kitchen lights to 60 percent"},
    {"ask": "Sum up the emails that came in overnight, and what is on my calendar today."},
    {"say": "Have a good day."}
  ]
}
```

| Step | On the page | What it does | Example |
|---|---|---|---|
| `do` | Switch devices | A simple command for lights, plugs, fans or timers, carried out by the [rules](#reasoning-by-code-then-by-the-model) | "Turn off the kitchen lights and the office fan" |
| `ask` | Ask the assistant | A request for the language model, which can use its tools. It speaks the answer | "What's the weather today, and is there anything on my calendar?" |
| `say` | Say something | Words to say as they are | "Good morning. Time to get up." |
| `brief` | Tell what's new | What is due, and news about the person's tasks, email and calendar. See [What's new](#whats-new) | Always `{"brief": "what's new"}` |

**One `do` step can switch several devices,** also in different ways: "set the kitchen to 50 percent and turn off the gym lights".
You don't need a step for each. Use the devices' exact names. If any part isn't understood, the routine isn't saved, and you are told
which step to change.

Only `name` and `steps` are needed. `days` is `daily`, `weekdays`, `weekends` or a list of days. `speak_on` is an Echo's name, a
list of names, or `all`. `"on": false` switches it off for now. `person` lets only that person's voice start or change it by
talking, and the assistant doesn't tell others what it does. It is also the person whose Google account the routine uses. It needs a name with a
voice profile or a connected account. The web page can't know who is using it, so there everybody's routines can be seen, tried and changed.

- **Code decides which routine you mean,** not the model. If a phrase is only nearly right, it asks "Did you mean...?".
- **A step that fails** doesn't stop the others.
- **"Undo that"** takes back all the lights and fans of a routine you just started, unless the model used a tool in it.
- **At a set time,** devices are switched without a word. Only `ask`, `say` and `brief` are spoken.
- **If the PC was asleep** or the assistant wasn't running, a routine that is more than 10 minutes late is skipped.
- **A routine that reads email or the calendar** needs `person` if people have connected their own accounts, and reads only that
  person's. If you make it by talking, it is filled in for you.
- **At a set time nobody's voice is checked.** Such a routine reads the email aloud on the Echo in `speak_on`, to whoever is there.
  Without `speak_on`, it is every Echo. Choose the room with care.
- **A model that doesn't answer** is given up on after 90 seconds for each `ask` step.

The code is in `agent/routines.py` and `voice/routine_clock.py`.

### Where the time goes

| Part of a reply | About |
|---|---|
| Making sure you have finished | 0.64 s |
| Speech to text | 0.1 s |
| Rules, for a light | up to 0.5 s, mostly waiting for the light |
| Model, for a short answer without tools | 1 s with thinking off, about 2.4 s with `low` |
| First sound of the voice | 0.1 s |

Measured on one PC with an RTX 5080. A request that needs a tool asks the model at least twice, so it takes longer.

### Power use

The graphics card works hard only while the model is answering. The rest of the time it idles, even with the model loaded.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/power-dark.svg">
  <img alt="Graphics card power during a conversation of 16 questions in just under 5 minutes. It is mostly low, with a spike of about a second for each answer. The highest is 326 watts, the average is 38 watts, and it settles at about 13 watts in between." src="docs/img/power-light.svg">
</picture>

| Graphics card | Power |
|---|---|
| Waiting, model loaded | About 13 W |
| While the model works on an answer | Usually 150 to 310 W, for about 1 second |
| Average over a conversation of 16 questions in 5 minutes | 38 W |

- **Per question:** about 0.13 Wh more than idling, so 1,000 questions use about 0.13 kWh. That includes the 5 to 20 seconds
  the card takes to settle again. A web search takes more, because the model runs at least twice.
- **What doesn't use the model:** requests that the rules handle, listening for "Hey Jarvis" (the Echo does that itself), and
  speech, which runs on the processor.
- **The rest of the PC isn't included.** It has to stay on for the assistant to work, and that probably uses more than the
  card does.

Measured once on one PC with an RTX 5080, using `nvidia-smi`, with thinking off. With thinking, the card works longer for each
question. Other cards will differ.

### Running on a smaller machine

Only the language model needs the graphics card. The rules, speech recognition and voice already run on the processor, so
this could be adapted to a less capable machine in three ways. The first needs only settings. The other two need small
code changes. None of the three has been tried yet.

**1. Keep the model on another computer.** Start it there with `start-server.ps1 -Network`. On the small machine, set the
environment variable `MUSE_BASE_URL` to its address, such as `http://192.168.1.50:8080/v1`, and `MUSE_API_KEY` to the key in
its `api-key.txt`. Windows Firewall on the model's computer has to allow the connection.

**2. Use a low-cost model in the cloud**, such as Anthropic's Claude Haiku 5.5 (`claude-haiku-5-5`). Strands supports it, so
the rules, tools and guard stay as they are.

- **What to change:** install `strands-agents[anthropic]`, and in `build_agent()` in `agent/home_agent.py` use
  `AnthropicModel` in place of `OpenAIModel`, with your own API key. In `voice/server.py`, change
  `thinking()`, whose settings are only for the local model, to a low effort setting to keep replies quick.
- **What you give up:** those requests are no longer private to your home. The words you said, the recent conversation and
  what the tools return, including email and calendar if connected, go to the provider. The sound of your voice doesn't.
  It also costs a little per request and needs the internet. Commands the rules understand still work without it.

**3. Use no model at all**, only the rules.

- **Would still work:** lights, plugs, fans, timers, the time and date, and follow-ups such as "undo that".
- **Would be lost:** open questions, loosely worded requests, and everything only the model can call today: weather,
  reminders, web search, local business lookup, email and calendar. Common ones, such as the weather, could get rules of
  their own.
- **What to change:** in `Engines.ask()`, answer "Sorry, I can't do that" where it now calls the agent. `api-key.txt` still has to
  exist, because the agent is set up when the server starts, but it can hold any text.

On a small machine, speech recognition and the voice would probably set the speed.

## What you need

- Windows 11. Some saved keys use Windows' own encryption, so other systems need changes.
- Python 3.13.
- English. The speech models are English only, and the weather is in Fahrenheit and miles an hour.
- An NVIDIA card with 16 GB of memory for the model this project uses. The speech models run on the processor.

## Setting it up

In PowerShell, from this folder:

1. Install the Python packages:

   ```powershell
   py -3.13 -m venv voice\.venv
   voice\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
   ```

   `requirements-lock.txt` has the exact version of every package this was tested with. `requirements.txt` lists only the
   ones used directly.

2. Download the models (about 17 GB):

   ```powershell
   voice\.venv\Scripts\python.exe download_models.py
   ```

3. Download a Windows CUDA build of [llama.cpp](https://github.com/ggml-org/llama.cpp/releases), with its CUDA files (tested with build
   13733), and unpack both into a folder here called `llama.cpp`, so that `llama.cpp\llama-server.exe` exists.

4. Make a key for the model server. It stays on your PC:

   ```powershell
   [guid]::NewGuid().ToString("N") | Out-File -Encoding ascii api-key.txt
   ```

5. Copy `settings.example.json` to `settings.json` and fill in what you use (see below).

6. Start `Start Muse Glimmer.cmd`, wait until it says it is listening, then start `voice\Start Voice.cmd`. The page opens
   at http://localhost:8090.

### settings.json

The Settings page can change most of these, and [an Echo](#asking-an-echo) a few. The others, such as the network addresses, are only in the file.

| Setting | What it is for |
|---|---|
| `latitude`, `longitude`, `city` | Your home, for the weather and local business lookup. The exact position is used only on your PC, to work out how far away places are. It is rounded to about a kilometre before anything is sent. The easiest way to fill it in is [your address](#your-home-address) on the Settings page |
| `clock` | `12` for "3:05 PM" or `24` for "15:05". 12 if you leave it out |
| `hue_one_room` | If all your Hue lights are in one room, its name in the Hue app, so they act as one. Otherwise leave it empty |
| `device_network` | The start of the addresses of your Kasa devices and fans, such as `192.168.1.` (three numbers, no `/24`). Empty: they aren't looked for |
| `tuya_client_id`, `tuya_schema` | Your own Tuya app details, for `Connect Fans.cmd` |
| `page_person` | If several people have connected Google: whose account the web page uses |
| `speaking_voice` | The [voice it speaks with](#choosing-a-voice). Choose it on the Settings page, which also downloads it. `alba` if you leave it out |
| `activity_days` | How many days the [activity log](#the-activity-log) is kept, from 0 to 90. 0 keeps nothing. 7 if you leave it out |
| `activity_full_details` | `true` also logs what is private, to find out what went wrong. `false` if you leave it out |
| `log_for_rules` | For developers: `true` lists the requests that no rule understood, to improve the rules. See [below](#privacy). `false` if you leave it out |
| `research_minutes` | How long it may go on [looking something up](#looking-things-up) in the background, from 1 to 30 minutes. Research for a task may take twice as long. 5 if you leave it out |
| `thinking` | How long the model [thinks first](#thinking-before-it-answers): `none`, `low`, `medium` or `high`. `questions` is for when you ask something, `timed_routines` for routines at a set time |
| `assistant` | For whom it [looks at email and the calendar](#whats-new), and when. See below |
| `voices` | How [voice profiles](#voice-profiles) behave. See below |

Inside `assistant`, all optional:

| Setting | Usually | What it does |
|---|---|---|
| `people` | whoever has connected Google | Whose email and calendar it looks at. Use the switch on the Tasks page instead of changing it here |
| `off` | nobody | Who has switched it off. It stays off for them |
| `look_times` | 07:00, 13:00, 19:00 | One to six times a day |
| `thinking` | `none` | How long the model thinks about each email. In our tests, more thinking took longer and wasn't better |
| `message_window` | 09:00 to 21:30 | Between which times it sends you a message by itself, in the phone app or Telegram |

Inside `voices`, all optional:

| Setting | Usually | What it does |
|---|---|---|
| `match` | 0.4 | The score needed to be recognised, from 0.2 to 0.9. **Raise it** if someone is taken for somebody else. **Lower it** if people with a profile are often not recognised |
| `mismatch` | 0.25 | Below this score, in at least a second of speech, it decides that somebody else has taken over the conversation. It can't be above `match` |
| `same_person_seconds` | 60 | How long a clearly recognised sentence is trusted: after its answer, a short or unclear one counts as the same person for this long, also for email and the calendar. 0 to 3600. With 0, every sentence must be recognised by itself |
| `forget_unknown_seconds` | 60 | How long after its last reply an unknown voice's conversation is forgotten |

To see the scores, look at the voice server's window: it shows one for each request to an Echo, once there is a profile.
What you save on the Settings page works at once. After changing the file by hand, restart the voice server. If a value makes no sense, it says so there and uses the usual one.

### Set up the phone app, Google and sending

This guide takes you from nothing to the first email that you approve on your phone. `Set up.cmd` goes through the same steps with you, opens the right pages and checks each step. Plan about 20 minutes.

You can stop at any time by typing `s`. When you start it again, it shows what is done and goes on from there.

**You need**

- the assistant, set up as described in [Setting it up](#setting-it-up)
- a phone with Face ID, a fingerprint reader or a passcode
- a Google account. What you do at Google is free. If Google offers a free trial or asks for a card, you can skip that

**Where you do what**

| Step | Where |
|---|---|
| 1. Start the assistant | PC |
| 2. Share the phone app with Tailscale | PC and phone |
| 3. Link your phone | PC and phone |
| 4. Create an OAuth 2.0 Client ID at Google | PC, in the browser |
| 5. Allow reading email and calendar | PC, in the browser |
| 6. Set up Face ID | Phone |
| 7. Install the sending program | PC |
| 8. Allow sending, and send the first email | Phone |

After each step, go back to the setup window on the PC and press Enter.

#### Step 1: Start the assistant

1. Double-click `Start Muse Glimmer.cmd` and wait until it says that it is listening. If the model is running already, don't start it again: two copies can fill the graphics card.
2. Double-click `voice\Start Voice.cmd`. Leave both windows open.
3. Double-click `Set up.cmd`. It shows a list of the eight steps. Press Enter to begin.

#### Step 2: Share the phone app with Tailscale

Tailscale connects your phone with the PC, also away from home. A personal account is free.

1. Install it on the PC from [tailscale.com/download](https://tailscale.com/download) and sign in. The PC's name in Tailscale becomes public, so choose one that says nothing about you.
2. Install it on your phone from the app store, and sign in to the same account.
3. In the setup window, press Enter, and answer `y` to **Share it?**
4. The first time, Tailscale shows a web address in the window. Open it and allow HTTPS. Leave Funnel off, because that would open the app to everyone.

#### Step 3: Link your phone

1. The Settings page opens on the PC. Under **Phone app**, press **Link a phone**.
2. Scan the code with your phone's camera. It works once, for ten minutes.
3. On an iPhone, tap **Share** in Safari, then **Add to Home Screen**. Open the app from the Home Screen from now on.
4. Press **Allow alerts** in the app.

#### Step 4: Create an OAuth 2.0 Client ID at Google

This lets the assistant ask Google for access to your account. You do it once, on Google's website for developers, [console.cloud.google.com](https://console.cloud.google.com). One client ID is enough for reading and for sending, and for everybody in your home.

The setup asks whether you have a project for the assistant already. Answer `n` the first time. Then it opens these pages one after the other. Use the same Google account on all of them, and check that your project's name is shown at the top.

1. **[Create a project](https://console.cloud.google.com/projectcreate).** Give it any name, such as Home, and press **Create**.
2. **[Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com).** Press **Enable**.
3. **[Google Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com).** Press **Enable**.
4. **[Consent screen](https://console.cloud.google.com/auth/overview).** Press **Get started**. Google calls your project an app here.
   - App name: anything
   - Audience: **External**
   - Email: yours
   - If there is no **Get started** button, this is done already.
5. **[Audience](https://console.cloud.google.com/auth/audience).** If the status is Testing, press **Publish app**. Otherwise Google signs you out every 7 days. You don't need to have it verified for your own use.
6. **[Clients](https://console.cloud.google.com/auth/clients).** Press **Create client**, and fill it in like this:

   | Field | What to enter |
   |---|---|
   | Application type | **Web application** |
   | Name | Anything |
   | Use this client for an AI-powered agent | Leave it unticked |
   | Authorized JavaScript origins | **Leave it empty** |
   | Authorized redirect URIs | Both addresses that the setup window shows. Press **Add URI** for each one |

   The two addresses look like this. Copy yours from the setup window, because the second one has your PC's own name in it:

   ```
   http://localhost:8099/google
   https://your-pc.your-network.ts.net/allowed
   ```

   The first one is for reading, the second one for sending.
7. Press **Create**. Then press **Download JSON** before you press OK, because Google doesn't show the secret again. Leave the file in your Downloads folder, and don't send it to anybody.
8. Press Enter in the setup window. It finds the file and moves it to `agent\google`.

#### Step 5: Allow reading email and calendar

1. If you use [voice profiles](#voice-profiles), the setup asks whose account it is. Choose the person.
2. It tells you who could see your email and calendar. Answer `y` to go on.
3. Google's sign-in opens. Choose your account.
4. **"Google hasn't verified this app"** is normal, because it is your own. Choose **Advanced**, then **Go to** your app.
5. Tick both boxes, for email and for calendar, and continue.
6. Go back to the setup window. It should say `Gmail: works` and `Calendar: works`.

Google asks only for reading here, and that is right. The permission to send comes in step 8, and only the sending program gets it. The assistant itself can't send.

#### Step 6: Set up Face ID

1. In the phone app, press the button at the top right.
2. Press **Set up Face ID for emails**, and confirm it. Your phone calls this a passkey.

#### Step 7: Install the sending program

1. The setup shows how many phones can approve emails from your address. If that is more than you have set up yourself, answer `n`. Otherwise answer `y`.
2. Windows asks for permission once. Say yes. The program gets a place where the assistant can't change it.

#### Step 8: Allow sending, and send the first email

1. In the phone app's chat, type `email me that the setup works`.
2. Read the email and tap **Send it**.
3. The app says **Allow sending first**. Tap **Go to Google** and allow it there. If Google says that the app isn't verified, choose **Advanced** and go on, as before. This happens only once.
4. Back in the app, tap **Send it** again and approve it with Face ID.
5. Press Enter in the setup window. It should say that everything is set up.

From now on, each email needs only your approval on the phone. [Writing emails](#writing-emails) explains how that is checked.

#### If something goes wrong

| What you see | What to do |
|---|---|
| "Invalid Origin: URIs must not contain a path or end with "/"" | An address is in the wrong box. Leave **Authorized JavaScript origins** empty, and put both addresses under **Authorized redirect URIs**, further down the same page |
| `redirect_uri_mismatch` | One of the addresses isn't exactly as the setup shows it. Correct it at Google. A change can take a few minutes to work |
| The setup doesn't find the file | It has to be in your Downloads folder, with both addresses in it. If your browser saves files somewhere else, move it to Downloads, or to `agent\google` in the assistant's folder. If you changed the addresses after downloading it, add a new secret to the client and download the file again |
| Gmail or Calendar doesn't say "works" | Check that both APIs are enabled in this project, and that you ticked both boxes. An API that was just enabled can need a few minutes. Then run `Connect Google.cmd` |
| Google signs you out after 7 days | The app's status is still Testing. Press **Publish app** on the Audience page, then sign in again |
| There is no **Allow alerts** button | Open the app from the Home Screen, not in Safari. If it still isn't there, close the app completely and open it again |
| There is no **Set up Face ID for emails** button | Close the app completely and open it again |
| Nothing happens after a step on the phone or at Google | Go back to the setup window on the PC and press Enter |

#### Add another person or phone

- **Another person's email:** they need a [voice profile](#voice-profiles) first. Then run `Connect Google.cmd`. The same client ID works for them.
- **A lost phone:** press **Unlink** on the Settings page, and remove the phone in Tailscale. Then link your new phone, set up Face ID on it and run `Set up.cmd` again, so that the sending program forgets the old one. Without a new phone, run `Set up sending.cmd` if somebody else still uses sending, or else `"Set up sending.cmd" remove`.
- **Another phone:** link it on the Settings page, set up Face ID on it, and run `Set up.cmd` again, so that the sending program knows it.

#### Start over, and go back

Close the assistant first. Then open a Command Prompt in the assistant's folder and type one of these, with the quotation marks:

| Command | What it does |
|---|---|
| `"Set up.cmd" start over` | Puts the Google sign-ins, the linked phones and the sending program aside, so that you can set them up again. Tasks, chats and settings stay |
| `"Set up.cmd" go back` | Brings the old setup back, and deletes what you set up since |
| `"Set up.cmd" keep new` | Deletes the old setup for good. The assistant can keep running for this one |

In PowerShell, put `& ` and a `.\` in front: `& ".\Set up.cmd" start over`.

If one of these is interrupted, run it again: it goes on where it stopped, and doesn't lose the old sign-ins.

Don't delete the old client ID at Google before you have used `keep new`, because `go back` needs it.

### Connecting things

- **Hue:** `voice\.venv\Scripts\python.exe agent\hue.py pair <address of the bridge>`, then press the button on the bridge.
- **Kasa:** found by themselves on `device_network`. This uses the older local protocol (TCP 9999), which not every Kasa
  device has.
- **Tuya fans:** add them to the Smart Life app, then run `Connect Fans.cmd`. It needs a client ID and schema that Tuya
  accepts for this kind of QR sign-in. None is included.
- **Web search and research:** put a [Tavily](https://tavily.com) key in `tavily-key.txt`.
- **Gmail and Calendar:** [the guide above](#set-up-the-phone-app-google-and-sending) sets them up together with sending. For reading only, without the phone app, run `Connect Google.cmd`. The first time, it shows the steps for creating a free OAuth 2.0 Client ID
  at [console.cloud.google.com](https://console.cloud.google.com/auth/clients), which takes about 10 minutes. The places where it's easy to go wrong:
  - **No "Get started" button?** The app's details may be filled in already. Go straight to Clients.
  - **Publish the app** on the Audience page. While its status is Testing, Google signs you out every 7 days. You don't need
    to have it verified for your own use.
  - **Choose Desktop app** as the type, and leave "Use this client for an AI-powered agent" unticked.
  - **Download the JSON file before you close the window** with the secret, because you can't get it again. Keep it to yourself.
  - **"Google hasn't verified this app"** is normal when you sign in, because it's your own app. Choose Advanced to go on, and
    tick both boxes.

  Before you sign in, it tells you who could see your email and calendar, and that they can show up in the [activity log](#the-activity-log) on your
  PC while full details are on. It goes on only if you say yes.

  At the end it tests both and says whether they work. It can only read, not send, delete or change anything. This has been
  tried with one real account. If you use [voice profiles](#voice-profiles), run it once for each person.
- **Echo Dot (optional):** the [web page](#the-web-page) needs no Echo, so try the assistant there first. Setting up a Dot
  comes in two parts, and only the first is needed:
  1. **Unlock it and install echo-dot-assist.** This is the hard part: it takes patience, and it can go wrong. This
     project has no unlocking steps of its own. Follow
     [echo-dot-assist's guide](https://github.com/Gamer92000/echo-dot-assist#readme) (there is
     [one for Windows](https://github.com/Gamer92000/echo-dot-assist/blob/main/docs/WINDOWS.md)), which links to the
     unlocking thread for each model.
  2. **Let it listen longer after a reply.** This is an extra for people who are used to building software. Everything else
     works without it. See [the patch and its steps](docs/follow-up-listening/README.md).

  Once echo-dot-assist is installed, put the Dot in Wyoming mode, choose
  "Hey Jarvis" as its wake word, then create `voice\echo.json` with `{"host": "<address of the Dot>"}`.
  - **Which Echo:** the **Echo Dot 2nd gen (2016)** is the easiest Dot to set up: a micro-USB cable, with no soldering and
    no opening the case. It is also the only one tried with this assistant. echo-dot-assist lists these as working too:
    - No soldering: Echo Show 5 and Echo Show 8 (1st and 2nd gen), and Echo Input (it has no speaker of its own)
    - Needs opening the case: Echo Dot 3rd gen (2018) and Echo 2nd gen (2017)

    Check its [list of supported Echos](https://github.com/Gamer92000/echo-dot-assist#supported-echos) for the exact model
    and firmware before you buy or unlock one. Setting up wipes the Echo, and a failed unlock can leave it unusable.
    Only unlock an Echo you own, and check that it is allowed where you live.
  - **Several Echos:** give each a name, such as its room, in `voice\echo.json`:

    ```json
    {"echos": [{"name": "Bedroom", "host": "192.168.1.30"}, {"name": "Office", "host": "192.168.1.31"}]}
    ```

    See [Several Echos](#several-echos) for how it is decided which one answers.
  - **Turn the wake sound off:** on the Dot's settings page (`http://<address of the Dot>:28931`), go to **Voice > Wake
    sound** and choose **Off**. Otherwise the Dot can hear its own tone and treat it as speech.
  - **Security:** the link to the Dot has no password or encryption, so keep both on a network you trust and give the Dot
    a fixed address in your router.

## Privacy

The sound of your voice is not saved, unless you set up a [voice profile](#voice-profiles): the sentences you repeat for it
are kept in `agent/data/voices`, on your PC only. Recognising people by voice is experimental, and not a security lock: see the
warning there. A voiceprint is personal data, so ask people before you add them. The text
of conversations is saved, and with a profile it is kept until you delete it. An unknown voice's conversation isn't saved. The web page listens to everyone in the room while
it is open and not muted, so let people know.

Keys, sign-ins, `settings.json` and saved conversations stay in files that `.gitignore` leaves out. Check that before you
share a copy.

The [web page](#the-web-page) opens only on the PC that runs the assistant. Other devices on your network can't reach it. The
[phone app](#phone-app) is a separate page, without settings and logs, and only for your own Tailscale network. The same
goes for the model server, unless you start it with `start-server.ps1 -Network`, which lets other devices that have the
key use it.

If you connect [Telegram](#telegram), what you ask there and what it answers passes through Telegram's servers.
With the [phone app](#phone-app) it goes straight to your phone, encrypted. Its alerts pass through the push service of the phone's maker, encrypted too.

The Hue key, the fans' keys, the task lists, the Google sign-in, the phone app's links and the Telegram bot's token are encrypted for your Windows account. `api-key.txt`, `tavily-key.txt`,
the file you download from Google and the saved conversations in `agent/data/` are not encrypted.

`agent/data/quick.jsonl` is a log of recent requests: the time, whether the rules or the model answered, and how long it
took. It keeps your words only for requests that seem to be about devices or timers. It is there to help improve the rules, and you can delete it.

`agent/data/assistant/unopened.jsonl` lists the websites that a search on the web couldn't open: the day, the site and the reason, at most 1,000 lines.
It doesn't have your question or the address of the page.

`agent/data/for-rules.jsonl` only exists if a developer sets `"log_for_rules": true` in `settings.json`. It lists each request that no rule understood: your words, which
tools the model used with what, and how long it took. That shows which sentences are worth a rule. Requests about email or the calendar and those of
an unknown voice are left out, but it is plain text and isn't deleted by itself, so leave it off for normal use.

`agent/data/activity` has the [activity log](#the-activity-log): what was asked and how it was answered, for 7 days. It isn't encrypted. It
leaves out what is private, apart from the answers to "what's new?", unless you switch on full details. The [setup assistant](#the-setup-assistant) can read it, with the model on your
PC. What you say to the setup assistant on the page isn't saved. What you ask it on an Echo is kept like any other request there.

## Tests

From `voice`, with the environment's Python. They use made-up devices, so nothing real is switched.

```
tests/test_tts.py            run first: makes the spoken clips the others use
tests/test_quick.py          the rules
tests/test_tools.py          the tools; add "model" to test the model's choices
tests/test_tasks.py          the task list and its page; add "model" to try ordinary sentences
tests/test_watches.py        what it keeps an eye on, with made-up pages; add "model" to try sentences
tests/test_looks.py          looking at email and the calendar, and "what's new?", with made-up emails
tests/judge_emails.py        how well the model judges made-up emails
tests/test_live.py           pronunciation
tests/test_times.py          clock times written out for the voice
tests/test_who.py            voice profiles and the history, without sound
tests/test_routines.py       routines; add "model" to test making them by talking
tests/test_listen.py         speech recognition and end of turn
tests/test_echo.py talking   also: waiting, trouble, followup, alerts, two, nearest, learn, people, private, routines
tests/test_phone.py          the phone app, with a made-up phone and Tailscale; add "--show" to look at it
tests/test_set_up.py         the guided setup, with a made-up Google, Tailscale and phone
tests/test_sending.py        the sending program with a made-up Google, and the way there from the phone app
tests/test_telegram.py       Telegram, with a made-up one
tests/test_admin.py          the web page: routines, activity, settings, voices, and who may use it
tests/test_research.py       reading web pages, following links and the background; add "model" to try the model on made-up websites
tests/test_helper.py         the setup assistant; add "model" to ask the model about a made-up log
tests/test_helper_voice.py   the setup assistant on the Echos; add "model" to try it with the model
tests/test_server.py         talking on the web page
```

`test_tools.py model`, `test_tasks.py model`, `test_watches.py model`, `test_helper.py model`, `test_helper_voice.py model`, `test_research.py model`, `judge_emails.py`, `test_echo.py` and `test_server.py` need the model server running.

## About this project

This is a personal hobby project, built with Claude Code. I'm sharing it as it is, in case it's useful or gives you ideas.
There is no support or warranty, and it isn't connected to my employer.

[CHANGELOG.md](CHANGELOG.md) lists what has changed.

## Credits and licences

By Thomas Rindfuss. This project's own code is under the [MIT licence](LICENSE).

None of the things below are included here, with two exceptions: our [patch for echo-dot-assist](docs/follow-up-listening/README.md)
contains a few lines of it, and `voice/web/samples` has a short recording of each voice. The rest are downloaded or used separately, and each has its own licence.

**Data**

- Weather data by [Open-Meteo.com](https://open-meteo.com/), under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  Its free service is for non-commercial use only. Its town search uses [GeoNames](https://www.geonames.org/).
- Local businesses: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, under the Open Database License,
  through the public [Overpass API](https://overpass-api.de/). Your address, if you look it up, goes through [Nominatim](https://nominatim.org/).

If you show or publish this data yourself, keep these credits with it.

**Models**

| Model | By | Licence |
|---|---|---|
| [Muse Glimmer 1.5 30B](https://huggingface.co/unsloth/Muse-Glimmer-1.5-30B-GGUF) | Meta, made smaller by Unsloth | Apache 2.0 |
| [Parakeet Unified EN 0.6B](https://huggingface.co/handy-computer/parakeet-unified-en-0.6b-gguf) | NVIDIA, converted by handy-computer | NVIDIA Open Model License |
| [Pocket TTS](https://huggingface.co/kyutai/pocket-tts-without-voice-cloning) | Kyutai | CC BY 4.0 |
| ["Alba" voice](https://huggingface.co/kyutai/tts-voices) | Voice acted by Alba MacKenna | CC BY 4.0 |
| Voices Anna, Azelma, Charles, Eponine, Eve, Fantine, George, Jane, Mary, Michael, Paul and Vera | Speakers of the [VCTK corpus](https://datashare.ed.ac.uk/handle/10283/3443), University of Edinburgh | CC BY 4.0 |
| Voices Bill Boerst, Caro Davy, Peter Yearsley and Stuart Bell | [Voice-Zero](https://github.com/OwenTyme/voice-zero), from LibriVox recordings | CC0 |
| Voices Javert and Marius | Volunteers of the [Unmute Voice Donation Project](https://unmute.sh/voice-donation) | CC0 |
| [Smart Turn v3](https://huggingface.co/pipecat-ai/smart-turn-v3) | Pipecat | BSD 2-Clause |
| [WeSpeaker ResNet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM) | The [WeSpeaker](https://github.com/wenet-e2e/wespeaker) project ([paper](https://arxiv.org/abs/2210.17016)), trained on VoxCeleb2 | CC BY 4.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Silero | MIT |

CC BY 4.0 is [here](https://creativecommons.org/licenses/by/4.0/). This project uses the models as they are downloaded.
The samples in `voice/web/samples` were made with Pocket TTS and these voices, and some were made louder. They are computer speech: the people
named here didn't say those words, and don't endorse this project.

**Software**

- [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) by Gamer92000, which makes the Echo Dot part possible.
  Getting into the Echo relies on the unlocking work of [R0rt1z2](https://github.com/R0rt1z2).
- [Strands Agents](https://github.com/strands-agents), [llama.cpp](https://github.com/ggml-org/llama.cpp),
  [transcribe.cpp](https://pypi.org/project/transcribe-cpp/), [tinytuya](https://github.com/jasonacox/tinytuya),
  [kaldi-native-fbank](https://github.com/csukuangfj/kaldi-native-fbank) (Apache 2.0) and Tuya's device sharing SDK.
  `requirements.txt` lists the other packages.

Product names belong to their owners. Not affiliated with or endorsed by Amazon or any other company named here.
