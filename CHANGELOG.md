# Changes

What you would notice when using or setting up the assistant, newest first. The full list is in the
[commits](https://github.com/Thomas-Rindfuss/local-voice-assistant/commits/main).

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
