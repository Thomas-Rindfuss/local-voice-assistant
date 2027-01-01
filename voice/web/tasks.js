// The task list. The building blocks (h, icon, api, toast, confirmBox and so on) are in app.js.

let taskList = null, taskAsked = 0, taskSeen = "", taskOpen = null;  // taskOpen: the task in the window, and how to show what became new there
const TASK_GROUPS = [["open", "To do"], ["waiting", "Waiting for someone else"], ["later", "Later"], ["closed", "Finished lately"]];
const TASK_BY = { voice: "by voice", page: "on this page", phone: "in the phone app", telegram: "in Telegram", clock: "by itself", lookup: "from the web", email: "from an email" };
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const dayAhead = n => { const d = new Date(); d.setDate(d.getDate() + n); return isoDay(d); };
function taskDay(day) {  // "Tomorrow", "Friday" or "Jan 9"
  const [y, m, d] = day.split("-").map(Number), then = new Date(y, m - 1, d), away = Math.round((then - new Date().setHours(0, 0, 0, 0)) / 864e5);
  if (away >= -1 && away <= 1) return ["Yesterday", "Today", "Tomorrow"][away + 1];
  if (away > 1 && away < 7) return then.toLocaleDateString([], { weekday: "long" });
  return then.toLocaleDateString([], { month: "short", day: "numeric", year: y === new Date().getFullYear() || Math.abs(away) < 180 ? undefined : "numeric" });
}

async function showTasks(quiet = false) {
  const mine = ++taskAsked, box = $("tasks");
  let found;
  try { found = await api("GET", "tasks?" + new URLSearchParams({ who: $("task-who").value })); } catch (e) { return mine === taskAsked && quiet !== true && failed(box, e, showTasks); }
  if (mine !== taskAsked) return;
  const text = JSON.stringify(found) + isoDay(new Date());
  if (quiet === true && text === taskSeen) return;  // nothing new, so leave the page alone
  // the rows are made again, so remember which one the keyboard was on
  const at = box.contains(document.activeElement) && document.activeElement, key = at && at.dataset.key, row = at ? [...box.querySelectorAll("[data-key]")].indexOf(at) : -1;
  taskSeen = text; taskList = found; drawTasks();
  if (taskOpen && $("editor").open) taskOpen(found.tasks);
  if (!at || $("editor").open || $("ask").open) return;
  const rows = [...box.querySelectorAll("[data-key]")];
  (rows.find(r => r.dataset.key === key && r.checkVisibility()) || (key ? rows[Math.min(row, rows.length - 1)] : box.querySelector("summary")) || $("task-title")).focus({ preventScroll: true });
}
function drawTasks() {
  const found = taskList, box = $("tasks"), pick = $("task-who");
  pick.replaceChildren(...found.people.map(p => h("option", { value: p.key }, p.key === "_home" ? p.name : `${p.name}’s tasks`)));
  pick.value = found.who; pick.hidden = found.people.length < 2;
  $("task-add").hidden = !!found.broken;
  if (found.broken) return box.replaceChildren(h("div", { cls: "notice bad" }, h("b", {}, "This list can’t be read"),
    h("span", {}, found.broken.copy ? `The file may be damaged. There is an older copy, made on ${taskDay(found.broken.copy)}. The damaged file is kept.` : "The file may be damaged, and there is no older copy. It is in agent/data/assistant."),
    found.broken.copy && h("button", { cls: "btn compact", onclick: async () => {
      try { await api("POST", "tasks/restore", { who: found.who }); toast("The older copy is back"); } catch (e) { toast(e.message, true); }
      showTasks();
    } }, "Use the older copy")));
  const words = $("task-find").value.toLowerCase().split(/\s+/).filter(Boolean);
  const all = found.tasks.filter(t => words.every(w => [t.title, t.now, t.expected, t.amount, ...t.numbers, ...t.finds.map(f => f.what), ...t.artifacts.map(a => a.title)].join(" ").toLowerCase().includes(w)));
  const parts = [];
  const profiles = found.people.filter(p => p.key !== "_home");
  if (found.who === "_home" && profiles.length && found.tasks.length) parts.push(h("div", { cls: "notice" }, h("b", {}, "This is the shared list from before there were voice profiles"),
    h("span", {}, "By voice, everyone now has their own list. You can move these tasks to one of them."),
    h("div", { cls: "tags" }, profiles.map(p => h("button", { cls: "btn compact", onclick: async () => {
      if (!await confirmBox(`Move all to ${p.name}?`, `${found.tasks.length === 1 ? "This task goes" : `These ${found.tasks.length} tasks go`} to ${p.name}’s list.`, "Move", false)) return;
      try { await api("POST", "tasks/move", { to: p.key }); toast(`Moved to ${p.name}’s list`); pick.value = p.key; } catch (e) { toast(e.message, true); }
      showTasks();
    } }, `Move to ${p.name}`)))));
  for (const [state, title] of TASK_GROUPS) {
    let some = all.filter(t => state === "closed" ? ["done", "dropped"].includes(t.state) : t.state === state);
    if (state === "closed") some.sort((a, b) => (b.closed || "").localeCompare(a.closed || ""));
    if (state === "later") some.sort((a, b) => a.look_again.localeCompare(b.look_again));
    if (!some.length) continue;
    const list = h("ul", { cls: "card tasks" }, some.map(taskRow));
    parts.push(state === "closed" ? h("details", { cls: "closed", open: words.length > 0 || $("tasks").querySelector("details.closed")?.open }, h("summary", {}, title, h("span", { cls: "count" }, some.length)), list)
      : h("section", {}, h("h2", { cls: "day" }, title, h("span", { cls: "count" }, some.length)), list));
  }
  if (!all.some(t => !["done", "dropped"].includes(t.state))) parts.unshift(h("div", { cls: "card blank" }, h("h2", {}, words.length ? "Nothing matches" : "Nothing to do"),
    h("p", {}, words.length ? "Try other words." : "Add something above, or say “Hey Jarvis, add call the plumber to my task list”.")));
  for (const d of found.looks?.doubts || []) parts.unshift(h("div", { cls: "notice" }, h("b", {}, "Are these the same thing?"), h("span", {}, `“${d.one}” and “${d.other}”`), h("div", { cls: "tags" },
    h("button", { type: "button", cls: "btn compact", "data-key": d.id + " same", onclick: () => looksDo("same", "They are one task now", { id: d.id }) }, "Yes, join them"),
    h("button", { type: "button", cls: "btn compact", "data-key": d.id + " apart", onclick: () => looksDo("apart", "They stay separate", { id: d.id }) }, "No, keep both"))));
  if (!words.length) parts.push(watchesCard(found.watches));
  if (found.looks) parts.push(looksCard(found.looks));
  box.replaceChildren(...parts);
}

// ---- what it keeps an eye on ----
function watchesCard(list) {
  const act = async (w, action, said, more = {}) => { try { await api("POST", "watches/" + (w ? w.id : 0), { who: taskList.who, action, ...more }); if (said) toast(said); } catch (e) { toast(e.message, true); } await showTasks(); };
  const small = (w, text, action, said, more) => h("button", { type: "button", cls: "btn compact", "data-key": `${w.id} ${action} ${more?.url || ""}`, onclick: () => act(w, action, said, more) }, text);
  const typed = watchesCard.typed ||= {}, field = (key, label, placeholder, button, done) => {
    const input = h("input", { type: "text", maxlength: 1000, "data-key": key, "aria-label": label, placeholder, autocomplete: "off", value: typed[key] || "", oninput: e => { typed[key] = e.target.value; } });
    return h("form", { cls: "add-find", onsubmit: e => { e.preventDefault(); const words = input.value.trim(); if (words) { typed[key] = ""; done(words); } } }, input, h("button", { cls: "btn compact" }, button));
  };
  if (!list) return h("section", { cls: "card looks" }, h("h2", {}, "Keeping an eye on"), h("p", { cls: "notice" }, "I can’t read this list, so nothing in it is checked. If you start over, you have to add your checks again."), h("div", { cls: "tags" }, h("button", { type: "button", cls: "btn compact", onclick: () => act(null, "start over", "You can add checks again") }, "Start over")));
  const link = url => h("a", { href: url, target: "_blank", rel: "noopener noreferrer", cls: "small" }, url);
  const one = w => h("li", {}, h("div", {}, h("b", {}, w.title), h("span", { cls: w.trouble ? "" : "dim" }, w.now)),
    w.state === "choose" && (w.candidates || []).map(c => h("div", { cls: "notice" }, h("b", {}, c.site), h("span", {}, c.title + (c.newest ? `. Newest there: ${c.newest}` : "")), link(c.url), h("div", { cls: "tags" }, small(w, "Check this page", "page", "It reads the page now", { url: c.url })))),
    h("div", { cls: "tags" }, w.state === "choose" && w.candidates && small(w, "Look again", "find", "It is looking for pages"), w.state === "on" && small(w, "Check now", "now", "It is checking"), w.state === "on" && small(w, "Pause", "pause", "Paused"), w.state === "paused" && small(w, "Resume", "resume", "It is checked again"),
      h("button", { type: "button", cls: "btn compact", "data-key": w.id + " delete", onclick: async () => { if (await confirmBox("Stop checking this?", `“${w.title}” is deleted, with what was found.`, "Delete")) act(w, "delete", "It isn’t checked any more"); } }, "Delete")),
    h("details", { open: looksOpen.has("w" + w.id), ontoggle: e => looksOpen[e.target.open ? "add" : "delete"]("w" + w.id) }, h("summary", { "data-key": w.id + " more" }, "Pages and changes"),
      h("ul", { cls: "lines" }, w.pages.map(p => h("li", {}, h("div", {}, h("span", {}, p.newest || p.site), link(p.url)), w.pages.length > 1 && h("div", { cls: "tags" }, small(w, "Take it off", "unpage", "It doesn’t read that page any more", { url: p.url })))),
        w.changes.map(c => h("li", {}, h("div", {}, h("span", {}, c.what), h("span", { cls: "dim small" }, when(c.at)))))), w.note && h("p", {}, w.note),
      field(w.id + " address", "Address of a page", "https://", "Check this page", url => act(w, "page", "It reads the page now", { url }))));
  return h("section", { cls: "card looks" }, h("h2", {}, "Keeping an eye on"), h("p", { cls: "dim" }, "It reads these web pages every day, and tells you when what you asked about changes, not when only the page does."),
    list.length > 0 && h("ul", { cls: "lines" }, list.map(one)), field("new watch", "What to keep an eye on", "Such as the firmware of your router", "Add", title => act(null, "add", "It is looking for pages that it can check", { title })));
}

// ---- the looks at email and the calendar ----
const looksOpen = new Set();  // which parts are unfolded, because the page is drawn again every few seconds
const nearDay = d => taskDay(d).replace(/^[TY](?=(oday|esterday|omorrow))/, c => c.toLowerCase());
const when = s => { const d = new Date(s); return `${nearDay(isoDay(d))} at ${timeOf(d)}`; };
const LOOK_WHY = { asked: "because you asked", first: "the first time", time: "at its set time", again: "a second try", routine: "before a routine", anyway: "at an email that was set aside" };
const LOOK_WHAT = { new: "new", changed: "changed", closed: "finished", asked: "maybe finished", told: "news", news: "news", calendar: "calendar", looked: "planned look" };
async function looksDo(what, said, more = {}) {
  try { await api("POST", "looks/" + what, { who: taskList.who, ...more }); if (said) toast(said); } catch (e) { toast(e.message, true); }
  await showTasks();
}
function looksCard(l) {
  const who = taskList.people.find(p => p.key === taskList.who), name = who.key === "_home" ? "everyone" : who.name;
  const small = (text, key, onclick, cls = "") => h("button", { type: "button", cls: "btn compact " + cls, "data-key": key, onclick }, text);
  const part = (key, title, count, ...inside) => h("details", { open: looksOpen.has(key), ontoggle: e => looksOpen[e.target.open ? "add" : "delete"](key) },
    h("summary", { "data-key": "looks " + key }, title, count !== null && h("span", { cls: "count" }, count)), ...inside);
  const line = (main, about, ...buttons) => h("li", {}, h("div", {}, h("span", {}, main), about && h("span", { cls: "dim small" }, about)), buttons.some(Boolean) && h("div", { cls: "tags" }, buttons));
  const flip = toggle(l.on, "Look at email and calendar", async e => {
    const on = e.target.checked;
    if (on && !await confirmBox(`Look at ${name === "everyone" ? "the shared" : name + "’s"} email and calendar?`, "Several times a day, it reads new email and the calendar on this PC and puts what matters on this task list. Nothing is sent, changed or marked as read. Anyone who can open this page on this PC can then read what it found.", "Switch on", false)) { e.target.checked = false; return; }
    try { await api("PUT", "looks", { who: taskList.who, on }); toast(on ? "It is looking now. The first time takes a few minutes." : "It is off. What it found stays here."); } catch (x) { toast(x.message, true); }
    showTasks();
  });
  const parts = [h("div", { cls: "looks-head" }, h("div", {}, h("h2", {}, "Email and calendar ", h("span", { cls: "tag" }, "Experimental")),
    h("p", { cls: "dim" }, l.running ? "Looking now…" : !l.account && !l.on ? "Connect a Google account first, with Connect Google on the PC." : !l.on ? "Off. When it is on, it looks for news about your tasks several times a day. Ask “what’s new?” to hear it."
      : `${l.last ? `Last looked ${when(l.last)}. ` : ""}Next: ${when(l.next)}.`)), (l.account || l.on) && flip)];
  if (l.broken) parts.push(h("div", { cls: "notice bad" }, h("b", {}, "Its notes can’t be read"), h("span", {}, "It has stopped looking, so that nothing is mixed up. Starting over reads the last two weeks again. Your tasks stay."),
    h("div", { cls: "tags" }, small("Start over", "looks over", () => looksDo("over", "It starts over at its next look")))));
  if (l.trouble && l.on) parts.push(h("div", { cls: "notice" }, h("b", {}, "It couldn’t look"), h("span", {}, l.trouble)));
  if (!l.broken) {
    const fresh = l.news.filter(n => !n.told), untold = fresh.length + taskList.tasks.filter(t => t.fresh).length;
    if (l.on || untold) parts.push(h("div", { cls: "tags" }, l.on && h("button", { type: "button", cls: "btn compact", "data-key": "looks now", disabled: l.running, onclick: () => looksDo("now", "It is looking") }, "Look now"),
      untold > 0 && small("Mark all as read", "looks seen", () => looksDo("seen", "It won’t say these again"))));
    if (l.aside.length + l.unread.length) parts.push(part("aside", "Set aside", l.aside.length + l.unread.length, h("p", { cls: "dim" }, "These emails try to give the assistant orders, or couldn’t be read. It did nothing with them. Look at them in your email first."),
      h("ul", { cls: "lines" }, [...l.aside.map(x => [x, "tries to give orders"]), ...l.unread.map(x => [x, "couldn’t be read"])].map(([x, why]) => line(x.subject || "(no subject)", `${x.sender}, ${nearDay(x.date)}, ${why}`,
        l.on && small("Look at it anyway", x.id + " anyway", async () => { if (await confirmBox("Look at it anyway?", "Do this only if you know the sender. It still can’t switch anything or send anything, but what it says may end up on your list.", "Look at it", false)) looksDo("anyway", "It is looking at it", { id: x.id }); }),
        small("Take it off", x.id + " clear", () => looksDo("clear", "", { id: x.id })))))));
    if (l.news.length) parts.push(part("news", "Other news", l.news.length, h("ul", { cls: "lines" }, l.news.map(n => line([!n.told && h("b", { cls: "new" }, "New "), n.text], [n.sender, nearDay(n.at)].filter(Boolean).join(", "),
      n.sender && small("Don’t tell me about this sender", n.id + " ignore", () => looksDo("ignore", `It leaves out ${n.sender} from now on`, { words: n.sender })))))));
    if (l.on || l.ignored.length) {
      const input = h("input", { type: "text", maxlength: 60, "data-key": "looks ignore", "aria-label": "What to leave out", placeholder: "Such as the name of a shop", autocomplete: "off", value: looksCard.typed || "", oninput: e => { looksCard.typed = e.target.value; } });
      parts.push(part("ignored", "What it leaves out", l.ignored.length, l.ignored.length > 0 && h("ul", { cls: "lines" }, l.ignored.map(i => line(i.name, `Since ${nearDay(i.at)}`, small("Stop leaving it out", i.id + " heed", () => looksDo("heed", `It tells you about ${i.name} again`, { id: i.id }))))),
        h("form", { cls: "add-find", onsubmit: e => { e.preventDefault(); const words = input.value.trim(); if (words) { looksCard.typed = ""; looksDo("ignore", `It leaves out ${words} from now on`, { words }); } } }, input, h("button", { cls: "btn compact" }, "Leave it out"))));
    }
    if (l.log.length) parts.push(part("log", "What it did", null, h("ul", { cls: "lines" }, l.log.map(x => line(
      x.trouble ? `Didn’t work: ${x.trouble}` : [`${x.read} ${x.read === 1 ? "email" : "emails"} read`, x.discarded && `${x.discarded} left out`, x.aside && `${x.aside} set aside`, x.failed && `${x.failed} couldn’t be read`, x.more && "went on a minute later"].filter(Boolean).join(", "),
      [`${when(x.at)}, ${LOOK_WHY[x.why] || x.why}, ${x.seconds} s`, ...x.changed.map(c => `${c.title} (${LOOK_WHAT[c.what] || c.what})`)].join(" · "))))));
    if (l.messages.length) parts.push(part("messages", "Messages to you", null, h("p", { cls: "dim" }, "What was worth a message. It is sent if the phone app or Telegram is linked, on the Settings page."),
      h("ul", { cls: "lines" }, l.messages.map(m => line(m.text, when(m.at) + (m.sent ? ", dealt with away from here" : ""))))));
  }
  if (l.used || l.broken) parts.push(h("div", { cls: "tags" }, small("Delete everything", "looks forget", async () => {
    if (await confirmBox("Delete everything?", `All tasks of ${name === "everyone" ? "the shared list" : name}, open and finished, with their history, what it keeps an eye on, and what the looks found and remember. The looks are switched off. It can’t be brought back.`, "Delete everything")) looksDo("forget", "Everything is deleted");
  }, "quiet")));
  return h("section", { cls: "card looks" }, parts);
}
async function taskAct(t, action, said, more = {}) {
  try { await api("PUT", "tasks/" + t.id, { who: taskList.who, rev: t.rev, action, ...more }); if (said) toast(said); } catch (e) { toast(e.message, true); }
  await showTasks();
}
function taskRow(t) {
  const closed = ["done", "dropped"].includes(t.state), today = isoDay(new Date());
  const late = !closed && t.due && t.due < today, soon = !closed && t.due === today, awaited = t.expected || t.state === "waiting";
  const looking = taskList.looking.includes(t.id), saved = looking ? "Looking it up…" : t.finds.length + t.artifacts.length ? `${t.finds.length + t.artifacts.length} saved` : "";
  return h("li", { cls: closed ? "closed" : "" },
    h("button", { type: "button", cls: "tick" + (t.state === "done" ? " on" : ""), "data-key": t.id + " tick", "aria-label": closed ? `Put back: ${t.title}` : `Done: ${t.title}`, title: closed ? "Put back" : "Done",
      onclick: () => taskAct(t, closed ? "open" : "done", closed ? "It is back on the list" : "Done") }, icon("check")),
    h("button", { type: "button", cls: "row-main", "data-key": t.id + " open", "aria-label": `Open: ${t.title}`, onclick: () => taskEdit(t) }, h("b", {}, t.title, t.fresh && h("span", { cls: "new" }, " New")), (t.question || t.now || saved && !closed) && h("span", { cls: "dim" }, [t.question || t.now, !closed && saved].filter(Boolean).join(" · "))),
    h("span", { cls: "when" }, t.state === "later" ? h("span", { cls: "tag" }, icon("clock"), `Back ${taskDay(t.look_again).replace(/^(To|Yes)/, c => c.toLowerCase())}`)
      : t.state === "dropped" ? h("span", { cls: "tag" }, "Dropped") : t.due && !closed && h("span", { cls: "tag" + (late ? " bad" : soon ? " on" : "") }, (t.expected ? t.expected[0].toUpperCase() + t.expected.slice(1) + ": " : "") + (late ? (t.expected ? "" : awaited ? "Was expected " : "Was due ") + taskDay(t.due).replace(/^Y/, c => t.expected ? c : "y") : taskDay(t.due)))));
}

function taskEdit(t) {
  const box = $("editor"), id = Object.fromEntries(["title", "note", "due", "until", "expected", "done", "numbers", "finds", "look"].map(k => [k, newId()]));
  const title = h("input", { type: "text", id: id.title, maxlength: 80, value: t.title, autocomplete: "off" });
  const note = h("textarea", { id: id.note, rows: 2, maxlength: 400, value: t.now });
  const expected = h("input", { type: "text", id: id.expected, maxlength: 80, value: t.expected, placeholder: "Such as “delivery”", autocomplete: "off" });
  const doneWhen = h("input", { type: "text", id: id.done, maxlength: 80, value: t.done_when, placeholder: "Such as “it has arrived”", autocomplete: "off" });
  const numbers = h("input", { type: "text", id: id.numbers, maxlength: 400, value: t.numbers.join(", "), placeholder: "Separate several with a comma", autocomplete: "off" });
  const due = h("input", { type: "date", id: id.due, value: t.due || "" });
  const until = h("input", { type: "date", id: id.until, min: dayAhead(1), value: t.look_again || dayAhead(7) });
  const states = [["open", "To do"], ["waiting", "Waiting"], ["later", "Later"], ["done", "Done"], ["dropped", "Dropped"]].map(([v, label]) =>
    [h("input", { type: "radio", name: "task-state", value: v, checked: v === t.state, onchange: () => { untilRow.hidden = chosen() !== "later"; } }), label]);
  const chosen = () => states.find(([i]) => i.checked)[0].value;
  const untilRow = h("div", { cls: "field", hidden: t.state !== "later" }, h("label", { for: id.until }, "Hide it until"), h("div", {}, until), h("p", {}, "It comes back on the list that day. It doesn’t ring: for that, ask for a reminder."));
  const problem = h("div", { cls: "notice bad", role: "alert", hidden: true });
  const show = (head, text, ...more) => { problem.replaceChildren(h("b", {}, head), h("span", {}, text), ...more); problem.hidden = false; problem.scrollIntoView({ block: "nearest" }); };
  const read = () => ({ title: title.value.trim(), note: note.value.trim(), due: due.value || null, expected: due.value ? expected.value.trim() : "", done_when: doneWhen.value.trim(), numbers: numbers.value, state: chosen(), ...(chosen() === "later" ? { until: until.value } : {}) });
  // For leaving: everything that is typed, also what isn't sent with the Save button
  const typed = () => JSON.stringify([read(), expected.value.trim(), ...[findName, findLink, question, noteTitle, noteText, lookFor].map(i => i.value.trim())]);
  const base = x => JSON.stringify([x.title, x.now, x.due, x.expected, x.done_when, x.numbers, x.state, x.look_again]);
  const shown = base(t);  // what the fields were filled with. rev only moves on while that is still so, and a Save can't undo a change unnoticed
  let start, rev = t.rev;
  const filled = read();
  const mine = () => Object.fromEntries(Object.entries(read()).filter(([k, v]) => v !== filled[k]));  // only what was changed here, so that nothing newer is put back
  const newest = x => { t = x; if (base(x) === shown) rev = x.rev; drawParts(x); };
  const send = async (action, more, said) => {
    try {
      await api("PUT", "tasks/" + t.id, { who: taskList.who, rev, action, ...more });
      start = null; box.close(); toast(said); showTasks();
    } catch (e) {
      const now = e.found?.now;
      if (!now) return show("Not saved", e.message);
      const label = { open: "to do", waiting: "waiting", later: "later", done: "done", dropped: "dropped" }[now.state];
      show("It was changed somewhere else meanwhile", `It is now: ${now.title}, ${label}${now.due ? ", due " + taskDay(now.due).replace(/^(To|Yes)/, c => c.toLowerCase()) : ""}${now.now ? ". " + now.now : ""}`,
        h("div", { cls: "tags" }, h("button", { type: "button", cls: "btn compact", onclick: () => { start = null; box.close(); showTasks().then(() => taskEdit(now)); } }, "Use that one"),
          h("button", { type: "button", cls: "btn compact", onclick: () => { rev = now.rev; send(action, action === "edit" ? mine() : more, said); } }, "Keep mine")));
    }
  };
  const save = h("button", { type: "button", cls: "btn primary", onclick: async () => {
    if (!title.value.trim()) { show("Not saved yet", "Give it a title."); return title.focus(); }
    if (due.validity.badInput) return show("Not saved yet", "The date isn’t complete.");
    if (expected.value.trim() && !due.value) { show("Not saved yet", "Give it a date too, or clear “What happens then”."); return due.focus(); }
    if (question.value.trim()) { show("Not saved yet", "You typed something to look up. Press “Look it up”, or clear it."); return question.focus(); }
    if (lookFor.value.trim()) { show("Not saved yet", "You typed something to check on a day. Press “Plan it”, or clear it."); return lookFor.focus(); }
    if (findLink.value.trim() && !findName.value.trim()) { show("Not saved yet", "Say what the link is."); return findName.focus(); }
    if ((findName.value.trim() && !await saveFind()) || ((noteTitle.value.trim() || noteText.value.trim()) && !await saveNote())) return;
    send("edit", mine(), "Saved");
  } }, "Save");
  const close = async () => { if (start === null || typed() === start || await confirmBox("Leave without saving?", "What you changed here will be lost.", "Leave")) { start = null; box.close(); } };
  const findsBox = h("div", { cls: "finds" }), kept = h("div", { cls: "kept" }), history = h("ol", { cls: "happened" });
  // What is saved with it changes at once, without the Save button, and leaves what is being typed alone
  const now = async (action, more, again = true) => {
    try { const r = await api("PUT", "tasks/" + t.id, { who: taskList.who, rev: t.rev, action, ...more }); newest(r.task); showTasks(); return true; }
    catch (e) {
      if (e.found?.now) { newest(e.found.now); if (again) return now(action, more, false); }  // these name what they are about, so they fit the newer one too
      toast(e.message, true); return false;
    }
  };
  const findName = h("input", { type: "text", maxlength: 80, "aria-label": "Something to save", placeholder: "Save an option", autocomplete: "off" });
  const findLink = h("input", { type: "url", maxlength: 2000, "aria-label": "Its web address, if there is one", placeholder: "https://…", autocomplete: "off" });
  const saveFind = async () => { const ok = await now("find", { text: findName.value, link: findLink.value.trim() }); if (ok) findName.value = findLink.value = ""; return ok; };
  const addFind = h("button", { type: "button", cls: "btn compact", onclick: async () => { if (!findName.value.trim() || await saveFind()) findName.focus(); } }, "Save it");
  const noteTitle = h("input", { type: "text", maxlength: 80, "aria-label": "Title of the note", placeholder: "Title", autocomplete: "off" });
  const noteText = h("textarea", { rows: 3, maxlength: 1500, "aria-label": "The note", placeholder: "Such as measurements, a phone number or what was agreed" });
  let writing = null;  // the note that is being changed
  const noteForm = h("div", { cls: "note-form", hidden: true }, noteTitle, noteText, h("div", { cls: "tags" },
    h("button", { type: "button", cls: "btn compact", onclick: () => noteTitle.value.trim() || noteText.value.trim() ? saveNote() : noteText.focus() }, "Save the note"),
    h("button", { type: "button", cls: "btn compact quiet", onclick: () => write() }, "Cancel")));
  const addNote = h("button", { type: "button", cls: "btn compact", onclick: () => write({}) }, "Write a note");
  const write = a => {  // open the form for a note, a new one, or close it
    writing = a?.id ?? null; noteTitle.value = a?.title || ""; noteText.value = a?.text || "";
    noteForm.hidden = !a; addNote.hidden = !!a; (a ? noteText : addNote).focus();
  };
  const saveNote = async () => {
    const link = writing && t.artifacts.find(a => a.id === writing)?.link;
    const ok = await now("write", { title: noteTitle.value, text: noteText.value, ...(writing ? { artifact: writing, link: link || "" } : {}) });
    if (ok) write();
    return ok;
  };
  // A day on which it looks again, in email too
  const lookOn = h("input", { type: "date", min: dayAhead(0), "aria-label": "On which day to look", value: "" });
  const lookFor = h("input", { type: "text", maxlength: 80, "aria-label": "What to look for", placeholder: "Such as “has it been sent?”", autocomplete: "off" });
  const plan = h("button", { type: "button", cls: "btn compact", onclick: async () => {
    if (!lookFor.value.trim()) return lookFor.focus();
    if (!lookOn.value) return lookOn.focus();
    if (await now("write", { title: lookFor.value, on: lookOn.value })) lookFor.value = lookOn.value = "";
  } }, "Plan it");
  const asks = h("div", { cls: "notice", hidden: true });
  const question = h("input", { type: "text", id: id.look, maxlength: 300, placeholder: "Such as “where can I buy this near me?”", autocomplete: "off" });
  const look = h("button", { type: "button", cls: "btn compact", onclick: async () => {
    if (question.value.trim().length < 3) return question.focus();
    look.disabled = true;
    try { await api("POST", `tasks/${t.id}/look`, { who: taskList.who, question: question.value }); question.value = ""; toast("It is being looked up. You can close this."); } catch (e) { toast(e.message, true); }
    await showTasks(); drawParts(t);
  } }, "Look it up");
  const lookNote = h("p", { role: "status" });
  for (const [input, button] of [[findName, addFind], [findLink, addFind], [question, look], [lookFor, plan], [lookOn, plan]]) input.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); button.click(); } };
  function drawParts(x) {
    t = x;
    asks.hidden = !x.question;
    if (x.question) asks.replaceChildren(h("b", {}, "A question about this task"), h("span", {}, x.question), h("div", { cls: "tags" },
      ...(["done", "dropped"].includes(x.state) ? [["It is still open", "open"], ["Leave it closed", x.state]] : [["Yes, it is done", "done"], ["No, not yet", x.state === "later" ? "open" : x.state]])
        .map(([label, action]) => h("button", { type: "button", cls: "btn compact", onclick: () => send(action, {}, "Saved") }, label))));
    const busy = taskList.looking.includes(x.id), at = findsBox.contains(document.activeElement) && document.activeElement.dataset.key;
    look.disabled = busy;
    lookNote.textContent = busy ? "Looking it up. The report and the options appear here, also if you close this." : "It searches the web in the background and saves a report and any options here. Don’t put anything private in the question.";
    findsBox.replaceChildren(x.finds.length ? h("ol", {}, x.finds.map(f => h("li", { cls: f.chosen ? "chosen" : "" },
      h("div", {}, f.link ? h("a", { href: f.link, target: "_blank", rel: "noopener noreferrer" }, f.what) : h("b", {}, f.what), f.detail && h("span", {}, f.detail),
        h("span", { cls: "dim small" }, [f.site, f.outside ? "found on the web" : "", taskDay(f.at).replace(/^[TY](?=(oday|esterday))/, c => c.toLowerCase())].filter(Boolean).join(", "))),
      h("button", { type: "button", cls: "btn compact" + (f.chosen ? " on" : ""), "data-key": f.id + " pick", "aria-pressed": f.chosen ? "true" : "false", "aria-label": `Choose: ${f.what}`, onclick: () => now("choose", { find: f.chosen ? null : f.id }) }, f.chosen ? "Chosen" : "Choose"),
      iconButton("close", `Take off: ${f.what}`, () => now("unfind", { find: f.id }))))) : h("p", { cls: "dim" }, "Nothing yet. Offers, shops and links to choose from can go here."));
    if (at) findsBox.querySelector(`[data-key="${at}"]`)?.focus();
    const unfolded = new Set([...kept.querySelectorAll("details[open]")].map(d => d.dataset.id)), held = kept.contains(document.activeElement) && document.activeElement.dataset.key;
    const from = url => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
    const out = (url, text) => h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text || from(url));
    kept.replaceChildren(...[...x.artifacts].reverse().map(a => h("details", { "data-id": String(a.id), open: unfolded.has(String(a.id)) },
      h("summary", { "data-key": a.id + " head" }, h("b", {}, a.title), h("span", { cls: "dim small" }, `${{ report: "Report from the web", note: "Your note", email: `Email from ${a.sender}`, look: a.done ? "Looked" : `Will look ${a.on ? nearDay(a.on) : ""}` }[a.kind] || a.kind}, ${a.kind === "email" ? nearDay(a.date) : a.kind === "look" && !a.done ? "planned " + stamp(a.at).replace(/^[TY](?=(oday|esterday))/, c => c.toLowerCase()) : stamp(a.at).replace(/^[TY](?=(oday|esterday))/, c => c.toLowerCase())}`)),
      a.question && a.question !== a.title && h("p", { cls: "dim" }, a.question),
      a.text && a.text !== a.title && h("p", { cls: "lead" }, a.text), a.kind === "email" && h("p", { cls: "dim small" }, "Only this summary is kept. The email itself is in your mailbox."),
      a.kind === "report" && !a.known && h("p", { cls: "dim" }, "This isn’t a full answer."),
      a.points?.length > 0 && h("ul", {}, a.points.map(p => h("li", {}, p.text, p.link && " ", p.link && h("span", { cls: "small" }, out(p.link))))),
      a.missing && h("p", {}, h("b", {}, "Not found or not sure: "), a.missing),
      a.elsewhere?.length > 0 && h("p", { cls: "dim small" }, "To look at yourself: ", a.elsewhere.flatMap((e, i) => [i ? "; " : "", `${e.text} `, out(e.link)])),
      a.links?.length > 0 && h("p", { cls: "dim small" }, "Read for this: ", a.links.flatMap((l, i) => [i ? ", " : "", out(l)])), a.link && h("p", {}, out(a.link)),
      h("div", { cls: "tags" }, a.kind === "note" && h("button", { type: "button", cls: "btn compact", "data-key": a.id + " write", onclick: async () => { if (!noteTitle.value.trim() && !noteText.value.trim() || await confirmBox("Leave the other note?", "What you typed there isn’t saved yet and will be lost.", "Leave it")) write(a); } }, "Change"),
        a.kind === "report" && taskList.can_look && h("button", { type: "button", cls: "btn compact", "data-key": a.id + " again", onclick: async () => { if (!question.value.trim() || question.value === a.question || await confirmBox("Replace your question?", "What you typed to look up will be lost.", "Replace")) { question.value = a.question; question.focus(); } } }, "Look again"),
        h("button", { type: "button", cls: "btn compact", "data-key": a.id + " remove", onclick: async () => { if (await confirmBox(`Delete this ${a.kind}?`, "It can’t be brought back.", "Delete")) { if (writing === a.id) write(); now("remove", { artifact: a.id }); } } }, "Delete")))));
    if (held) kept.querySelector(`[data-key="${held}"]`)?.focus();
    const seen = new Set([...history.querySelectorAll("details[open]")].map(d => d.dataset.at)), first = !history.children.length;
    let newestDone = false;
    history.replaceChildren(...[...x.history].reverse().map(e => {
      const words = e.what.replace(/\d{4}-\d\d-\d\d/g, taskDay), from = `${stamp(e.at)}, ${e.email ? `from an email of ${e.email.sender}: “${e.email.subject}”` : TASK_BY[e.by] || e.by}`;
      if (!e.title || e.title === e.what) return h("li", { cls: e.fact ? "fact" : "" }, h("span", {}, words), h("span", { cls: "dim small" }, from));
      const open = first ? !newestDone : seen.has(e.at + e.title); newestDone = true;  // the newest one is unfolded, the others need a click
      return h("li", { cls: e.fact ? "fact" : "" }, h("details", { open, "data-at": e.at + e.title }, h("summary", {}, h("b", {}, e.title), h("span", { cls: "dim small" }, stamp(e.at))), h("p", {}, words), h("p", { cls: "dim small" }, from.slice(stamp(e.at).length + 2).replace(/^./, c => c.toUpperCase()))));
    }));
  }
  taskOpen = tasks => {
    const found = tasks.find(x => x.id === t.id);
    if (found && found.rev >= t.rev) newest(found);
  };
  const stamp = s => { const d = new Date(s); return `${dayOf(d)}, ${timeOf(d)}`; };
  box.replaceChildren(
    h("header", {}, h("h2", { id: "editor-title" }, "Task"), iconButton("close", "Close", close)),
    h("div", { cls: "fields" }, problem, asks,
      h("div", { cls: "field" }, h("label", { for: id.title }, "What"), title, t.amount && h("p", {}, `Amount: ${t.amount}`)),
      h("div", { cls: "field" }, h("label", { for: id.note }, "Where it stands now"), note, h("p", {}, "When you change this, the old one stays in the history.")),
      h("div", { cls: "pair" }, h("div", { cls: "field" }, h("label", { for: id.due }, "Next date"), h("div", {}, due)),
        h("div", { cls: "field" }, h("label", { for: id.expected }, "What happens then"), expected)),
      h("fieldset", { cls: "field" }, h("legend", {}, "Whose turn it is"), h("div", { cls: "segments" }, states.map(([i, label]) => h("label", {}, i, h("span", {}, label))))), untilRow,
      h("div", { cls: "pair" }, h("div", { cls: "field" }, h("label", { for: id.done }, "Finished when"), doneWhen),
        h("div", { cls: "field" }, h("label", { for: id.numbers }, "Order or case numbers"), numbers)),
      h("div", { cls: "field" }, h("b", {}, "Options"), findsBox, h("div", { cls: "add-find" }, findName, findLink, addFind)),
      h("div", { cls: "field" }, h("b", {}, "Reports and notes"), kept, noteForm, addNote),
      taskList.can_look && h("div", { cls: "field" }, h("label", { for: id.look }, "Look something up for it"), h("div", { cls: "add-find" }, question, look), lookNote),
      taskList.looks && h("div", { cls: "field" }, h("b", {}, "Check again on a day"), h("div", { cls: "add-find" }, lookFor, lookOn, plan), h("p", {}, taskList.looks.on ? "On that day it looks in your email, and “what’s new?” tells you what it found. It ends by itself when the task is done." : "It needs the looks at your email, at the bottom of the Tasks page. They are off now.")),
      h("div", { cls: "field" }, h("b", {}, "History"), history)),
    h("footer", {}, h("button", { type: "button", cls: "btn danger", onclick: async () => {
      if (await confirmBox("Delete this task?", "It is gone for good, with its history. To keep that, choose Dropped instead.", "Delete")) send("delete", {}, "Deleted");
    } }, "Delete"), t.joined && h("button", { type: "button", cls: "btn quiet", title: t.joined.join(" / "), onclick: () => send("split", {}, "They are two tasks again") }, "Separate again"),
      h("button", { type: "button", cls: "btn push", onclick: close }, "Cancel"), save));
  drawParts(t);
  start = typed();
  const opened = taskOpen;
  box.addEventListener("close", () => { if (taskOpen === opened) taskOpen = null; }, { once: true });
  box.oncancel = e => { e.preventDefault(); close(); };
  box.showModal();
}

$("task-who").onchange = () => showTasks();
$("task-find").oninput = () => taskList && drawTasks();
$("task-add").onsubmit = async e => {
  e.preventDefault();
  const title = $("task-title"), due = $("task-due"), send = $("task-add").querySelector("button");
  if (!title.value.trim() || !taskList || send.disabled) return title.focus();
  send.disabled = true;
  try {
    await api("POST", "tasks", { who: taskList.who, title: title.value, due: due.value || null });
    title.value = due.value = ""; $("task-find").value = ""; await showTasks();
  } catch (x) { toast(x.message, true); }
  send.disabled = false; title.focus();
};
