---
name: reading-the-log
description: How to find out what the assistant did, why it was slow, wrong or refused, from the activity log. Open it before you explain anything that happened.
---
1. Use look_at_log. "The last one" is the first entry. For a routine or a topic, search with a word from it.
2. Open the entry with open_log_entry before you explain a cause or a time. The headline alone isn't enough.
3. Answer with what happened, then the cause, then what would help. If something can be fixed with a setting or a routine, propose it.

How to read it:
- "A rule in the code" means no language model was needed. That takes well under a second.
- "seconds in all" is until the whole answer was ready, not until it began to speak. It speaks the first sentence while it works on the rest.
- Slow answers: add up the steps. Long "the model worked" steps are thinking and writing. A tool that takes long is a service on the internet.
- One "ask" step that wants two things, such as the weather and the emails, has to finish both before it can say either. As two steps, it can say the first while it works on the second.
- The voice line shows how alike the voice was to each person. "not sure" means the score was below "Score for a match". Short phrases score lower, so a longer phrase helps more than a lower score.
- "Private" or "not kept" means it read email, the calendar or earlier conversations. Only the tools and the times are in the log then. "Full details, for debugging" keeps the rest from then on, not for what is past.
- A wrong answer: compare what the tool was given with what the user wanted. Say if the tool was given something else, such as another day.
- Nothing about the request in the log: no Echo heard it as a request. Look with see_status whether that Echo is connected.
