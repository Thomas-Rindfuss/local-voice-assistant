// Routines, the activity log, settings and status. $ comes from talk.js, and the Tasks page is in tasks.js.
// Text from the server is only ever put in as text, never as HTML: it can hold words from web pages.

// ---- building blocks ----
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) el[name] = value;
    else if (["value", "checked", "selected"].includes(name)) el[name] = value;
    else el.setAttribute(name === "cls" ? "class" : name, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter(c => c !== null && c !== undefined && c !== false && c !== ""));
  return el;
}
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#i-" + name); svg.append(use); svg.setAttribute("aria-hidden", "true");
  return svg;
}
const iconButton = (name, label, onclick, more = {}) => h("button", { type: "button", cls: "icon-btn", "aria-label": label, title: label, onclick, ...more }, icon(name));
const toggle = (checked, label, onchange) => h("label", { cls: "switch" }, h("input", { type: "checkbox", role: "switch", checked, "aria-label": label, onchange }), h("i"));
let ids = 0;
const newId = () => "f" + ++ids;

async function api(method, path, body) {
  let answer;
  try {
    answer = await fetch("/api/" + path, { method, headers: method === "GET" ? {} : { "Content-Type": "application/json" }, body: method === "GET" ? undefined : JSON.stringify(body ?? {}) });
  } catch { throw new Error("The voice server isn't answering. Is it running?"); }
  const found = await answer.json().catch(() => ({}));
  if (!answer.ok) throw Object.assign(new Error(found.error || (typeof found.detail === "string" && found.detail) || `Something went wrong (${answer.status}).`), { found });
  return found;
}
function toast(text, bad = false) {
  const el = h("div", { cls: "toast" + (bad ? " bad" : "") }, text);
  $("toasts").append(el); setTimeout(() => el.remove(), bad ? 7000 : 3000);
}
function confirmBox(title, text, action, danger = true) {
  return new Promise(done => {
    const box = $("ask"), finish = yes => { box.onclose = null; box.close(); done(yes); };
    box.replaceChildren(h("h2", { id: "ask-title" }, title), h("p", {}, text),
      h("div", {}, h("button", { type: "button", cls: "btn", onclick: () => finish(false) }, "Cancel"),
        h("button", { type: "button", cls: "btn primary" + (danger ? " danger" : ""), onclick: () => finish(true) }, action)));
    box.onclose = () => done(false); box.showModal();
  });
}
function chooseBox(title, text, options) {  // the option that was pressed, or null. The whole row can be pressed
  return new Promise(done => {
    const box = $("ask"), finish = one => { box.onclose = null; box.close(); done(one); };
    box.replaceChildren(h("h2", { id: "ask-title" }, title), h("p", {}, text),
      h("ul", { cls: "choices" }, options.map(o => h("li", {}, h("button", { type: "button", cls: "choice", onclick: () => finish(o) }, h("span", {}, o.label), h("span", { cls: "use" }, "Use this"))))),
      h("div", {}, h("button", { type: "button", cls: "btn", onclick: () => finish(null) }, "None of these")));
    box.onclose = () => done(null); box.showModal();
  });
}
const failed = (box, e, again) => box.replaceChildren(h("div", { cls: "card blank" }, h("h2", {}, "This couldn’t be loaded"), h("p", {}, e.message), h("button", { cls: "btn", onclick: again }, "Try again")));

let clock24 = false;
const timeOf = (d, seconds = false) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: seconds ? "2-digit" : undefined, hour12: !clock24 });
function dayOf(d) {
  const away = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  return away === 0 ? "Today" : away === 1 ? "Yesterday" : d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
}
const secs = s => s === undefined || s === null ? "" : s < 0.05 ? "under 0.1 s" : s < 10 ? s.toFixed(1) + " s" : Math.round(s) + " s";

// ---- which page ----
const VIEWS = { talk: null, tasks: showTasks, routines: showRoutines, activity: showActivity, settings: showSettings, status: showStatus };
let view = "talk", refresher = null;
function go() {
  const wanted = location.hash.slice(1);
  if (wanted === "main") return $("main").focus();
  const before = view;
  view = wanted in VIEWS ? wanted : "talk";
  document.body.dataset.view = view;
  for (const name in VIEWS) $("view-" + name).hidden = name !== view;
  for (const a of document.querySelectorAll("nav a")) a.hash === "#" + view ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  document.title = view === "talk" ? "Local Voice Assistant" : view[0].toUpperCase() + view.slice(1) + " · Local Voice Assistant";
  clearInterval(refresher); hush();
  if (before !== view) $("main").scrollTop = 0;
  VIEWS[view]?.();
  if (view === "status") refresher = setInterval(() => !document.hidden && showStatus(), 5000);
  if (view === "tasks") refresher = setInterval(() => !document.hidden && (!$("editor").open || taskOpen) && !$("ask").open && showTasks(true), 4000);
  if (view === "activity") refresher = setInterval(() => !document.hidden && newActivity(), 4000);
}
addEventListener("hashchange", go);

// ---- routines ----
let book = null;
async function showRoutines() {
  const box = $("routines");
  try { book = await api("GET", "routines"); } catch (e) { return failed(box, e, showRoutines); }
  // the list can be long: choose whose to see
  const names = [...new Map([...book.people.map(p => p.name), ...book.routines.map(r => r.person).filter(Boolean)].map(p => [p.toLowerCase(), p])).values()];
  const pick = $("whose"), chosen = [...names.map(n => n.toLowerCase()), "", "*"].includes(pick.value) && pick.options.length ? pick.value : "*";
  pick.replaceChildren(h("option", { value: "*" }, "All routines"), h("option", { value: "" }, "Not tied to a person"), ...names.map(n => h("option", { value: n.toLowerCase() }, `${n}’s routines`)));
  pick.value = chosen; $("whose-row").hidden = !names.length || !book.routines.length;
  const found = book.routines.filter(r => $("whose-row").hidden || chosen === "*" || r.person.toLowerCase() === chosen);
  const cards = found.map(routineCard);
  if (book.routines.length && !found.length) cards.push(h("div", { cls: "card blank" }, h("h2", {}, "None here"), h("p", {}, "Choose “All routines” to see the others.")));
  for (const b of book.broken) cards.unshift(h("div", { cls: "notice" }, h("b", {}, `${b.file} is left out`), h("span", {}, `There is a mistake in this file: ${b.why}. It is in agent/data/routines.`)));
  if (!book.routines.length) cards.push(h("div", { cls: "card blank" }, h("h2", {}, "No routines yet"),
    h("p", {}, "A routine runs several steps at once: say “good night” and the lights go off, or hear a briefing at 7:30 every weekday."),
    h("button", { cls: "btn primary", onclick: () => edit() }, icon("plus"), "Make your first routine")));
  box.replaceChildren(...cards);
}
$("whose").onchange = showRoutines;
function lastRan(r) {
  if (!r.ran_at) return h("p", { cls: "last" }, "Hasn’t run yet");
  const d = new Date(r.ran_at * 1000);
  return h("p", { cls: "last" + (r.trouble ? " bad" : "") }, `Last ran ${dayOf(d).toLowerCase().replace(/^(?!today|yesterday)./, c => "on " + c.toUpperCase())} at ${timeOf(d)}${r.trouble ? ". Problem: " + r.trouble : ""}`);
}
function routineCard(r) {
  const result = h("div", { cls: "result", hidden: true, role: "status" });
  const run = h("button", { cls: "btn compact", onclick: async () => {
    run.disabled = true; run.lastChild.textContent = "Running"; result.hidden = false;
    result.textContent = "Running it now. A step for the assistant can take a minute.";
    try {
      const done = await api("POST", `routines/${encodeURIComponent(r.id)}/run`);
      result.textContent = [done.said && "It would say: " + done.said.trim(), done.trouble && "Problem: " + done.trouble, !done.said && !done.trouble && "Done. It has nothing to say."].filter(Boolean).join("\n");
    } catch (e) { result.textContent = e.message; }
    run.disabled = false; run.lastChild.textContent = "Try it";
  } }, icon("play"), h("span", {}, "Try it"));
  const card = h("article", { cls: "card routine" + (r.on ? "" : " off") },
    toggle(r.on, `${r.name} is switched on`, async e => {
      const on = e.target.checked;
      try {
        await api("PUT", "routines/" + encodeURIComponent(r.id), { version: r.version, routine: { ...r.routine, on } });
        toast(`${r.name} is ${on ? "on" : "off"}`);
      } catch (x) { toast(x.message, true); }
      showRoutines();
    }),
    h("div", { cls: "what" }, h("h2", {}, r.name), r.routine.description && h("p", { cls: "dim about" }, r.routine.description),
      h("div", { cls: "tags" }, r.when && h("span", { cls: "tag" }, icon("clock"), r.when.replace(/^at /, "")), r.phrases.map(p => h("span", { cls: "tag" }, `“${p}”`)),
        h("span", { cls: "tag" }, `${r.routine.steps.length} step${r.routine.steps.length > 1 ? "s" : ""}`), r.person && h("span", { cls: "tag" }, r.google ? `${r.person}’s Google account` : `For ${r.person}`)),
      lastRan(r)),
    h("div", { cls: "acts" }, run, h("button", { cls: "btn compact", "aria-label": "Edit " + r.name, onclick: () => edit(r) }, icon("edit"), "Edit")), result);
  return card;
}

const DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const SETS = { daily: DAYS, weekdays: DAYS.slice(0, 5), weekends: DAYS.slice(5) };
const KINDS = {  // label, explanation, example
  do: ["Switch devices", "One or more lights, fans or plugs, by their exact names.", "Turn off the kitchen lights and the office fan"],
  ask: ["Ask the assistant", "Anything you could ask out loud. It speaks the answer.", "What’s the weather today, and is there anything on my calendar?"],
  say: ["Say something", "It says exactly these words.", "Good morning. Time to get up."],
  brief: ["Tell what’s new", "What is due, and news about your tasks, email and calendar. Needs no words. For email, connect a Google account first.", ""],
};
function edit(r = null) {
  const box = $("editor"), old = r?.routine ?? { name: "", description: "", steps: [{ do: "" }] };
  const id = { name: newId(), about: newId(), time: newId(), whose: newId() };
  const name = h("input", { type: "text", id: id.name, maxlength: 60, value: old.name, placeholder: "Good night", autocomplete: "off" });
  const about = h("input", { type: "text", id: id.about, maxlength: 200, value: old.description || "", placeholder: "Turns everything off for the night", autocomplete: "off" });

  // what starts it
  const phrases = h("div", { cls: "list" });
  const addPhrase = (text = "", focus = false) => {
    const input = h("input", { type: "text", value: text, placeholder: "time for bed", "aria-label": "Phrase", maxlength: 200 });
    const row = h("div", { cls: "line" }, input, iconButton("close", "Remove this phrase", () => row.remove()));
    phrases.append(row); if (focus) input.focus();
  };
  (old.phrases || []).forEach(p => addPhrase(p));
  const time = h("input", { type: "time", id: id.time, value: old.time || "07:30" });
  const chosen = new Set(old.time ? (typeof old.days === "string" && SETS[old.days.toLowerCase()]) || [old.days || DAYS].flat().map(d => d.trim().toLowerCase()) : DAYS);
  const days = DAYS.map(d => h("input", { type: "checkbox", value: d, checked: chosen.has(d), "aria-label": d }));
  const timed = h("div", { cls: "list", hidden: !old.time }, h("div", { cls: "line" }, h("label", { for: id.time }, "At"), h("div", {}, time)),
    h("div", { cls: "days", role: "group", "aria-label": "Days" }, days.map(d => h("label", {}, d, h("span", {}, d.value.slice(0, 3).replace(/^./, c => c.toUpperCase()))))));
  const timeOn = toggle(!!old.time, "Run at a set time", e => { timed.hidden = !e.target.checked; });

  // steps
  const steps = h("div", { cls: "list" });
  const number = () => [...steps.children].forEach((el, i, all) => {
    el.firstChild.textContent = i + 1;
    const [up, down, gone] = el.querySelectorAll(".icon-btn");
    up.disabled = i === 0; down.disabled = i === all.length - 1; gone.disabled = all.length === 1;
  });
  const addStep = (step = { do: "" }, focus = false) => {
    const [kind, words] = Object.entries(step)[0];
    const help = h("p", { id: newId() });
    const text = h("textarea", { rows: 2, "aria-label": "What this step does", "aria-describedby": help.id, value: words });
    const explain = k => { text.hidden = k === "brief"; help.replaceChildren(KINDS[k][1], ...(KINDS[k][2] ? [h("br"), `Example: “${KINDS[k][2]}”`] : [])); };
    explain(kind);
    const pick = h("select", { "aria-label": "Kind of step", onchange: () => explain(pick.value) }, Object.entries(KINDS).map(([k, [label]]) => h("option", { value: k, selected: k === kind }, label)));
    const el = h("div", { cls: "step" }, h("b"), h("div", {}, h("div", { cls: "line" }, pick,
      iconButton("up", "Move up", () => { el.previousElementSibling?.before(el); number(); }), iconButton("down", "Move down", () => { el.nextElementSibling?.after(el); number(); }),
      iconButton("trash", "Remove this step", () => { el.remove(); number(); })), text, help));
    el.read = () => ({ [pick.value]: pick.value === "brief" ? "what's new" : text.value.trim() });
    steps.append(el); number(); if (focus) text.focus();
  };
  old.steps.forEach(s => addStep(s));

  // where it speaks, and whose it is
  const where = [old.speak_on || []].flat(), echos = [...new Set([...book.echos, ...where.filter(w => w !== "all")])];
  const speak = echos.map(e => h("input", { type: "checkbox", value: e, checked: where.includes("all") && !FAR.includes(e) || where.some(w => w.toLowerCase() === e.toLowerCase()) }));
  const mine = (old.person ?? (r || $("whose-row").hidden ? "" : $("whose").value.replace("*", ""))).toLowerCase();
  const people = [...book.people]; if (old.person && !people.some(p => p.name.toLowerCase() === mine)) people.push({ name: old.person, google: false });
  const whose = h("select", { id: id.whose }, h("option", { value: "" }, "Nobody in particular"),
    people.map(p => h("option", { value: p.name, selected: p.name.toLowerCase() === mine }, p.google ? `${p.name} (Google account)` : `${p.name} (no Google account)`)));

  const problem = h("div", { cls: "notice bad", role: "alert", hidden: true });
  const read = () => {
    const made = { name: name.value.trim(), description: about.value.trim(), phrases: [...phrases.querySelectorAll("input")].map(i => i.value.trim()).filter(Boolean) };
    if (timeOn.firstChild.checked) {
      made.time = time.value;
      const on = days.filter(d => d.checked).map(d => d.value);
      made.days = Object.keys(SETS).find(k => SETS[k].join() === on.join()) || on;
    }
    const on = speak.filter(s => s.checked).map(s => s.value);
    if (on.length) made.speak_on = where.includes("all") && !on.some(o => FAR.includes(o)) && on.length === speak.filter(s => !FAR.includes(s.value)).length ? "all" : on.length === 1 ? on[0] : on;
    if (whose.value) made.person = whose.value;
    if (old.on === false) made.on = false;
    made.steps = [...steps.children].map(s => s.read());
    return made;
  };
  const show = (text, step = 0) => {
    problem.replaceChildren(h("b", {}, "Not saved yet"), h("span", {}, text)); problem.hidden = false; problem.scrollIntoView({ block: "nearest" });
    [...steps.children].forEach((s, i) => s.classList.toggle("wrong", i + 1 === step));
  };
  const save = h("button", { type: "button", cls: "btn primary", onclick: async () => {
    const made = read(), empty = made.steps.findIndex(s => !Object.values(s)[0]);
    if (!made.name) { show("Give it a name."); return name.focus(); }
    if (timeOn.firstChild.checked && !made.time) return show("Choose a time.");
    if (timeOn.firstChild.checked && !made.days.length) return show("Choose at least one day.");
    if (empty >= 0) return show(`Step ${empty + 1} is empty. Fill it in, or remove it.`, empty + 1);
    save.disabled = true;
    try {
      await (r ? api("PUT", "routines/" + encodeURIComponent(r.id), { version: r.version, routine: made }) : api("POST", "routines", { routine: made }));
      start = null; box.close(); toast(`${made.name} is saved`); showRoutines();
    } catch (e) { show(e.message, Number(/^Step (\d+)/.exec(e.message)?.[1] || 0)); }
    save.disabled = false;
  } }, "Save");
  let start = null;
  const close = async () => { if (start === null || JSON.stringify(read()) === start || await confirmBox("Leave without saving?", "What you changed here will be lost.", "Leave")) { start = null; box.close(); } };
  box.replaceChildren(
    h("header", {}, h("h2", { id: "editor-title" }, r ? "Edit routine" : "New routine"), iconButton("close", "Close", close)),
    h("div", { cls: "fields" }, problem,
      h("div", { cls: "field" }, h("label", { for: id.name }, "Name"), name),
      h("div", { cls: "field" }, h("label", { for: id.about }, "What it does"), about, h("p", {}, "One short sentence, so that you and the assistant can find it again.")),
      h("fieldset", { cls: "field" }, h("legend", {}, "Starts when someone says"), phrases,
        h("div", { cls: "list" }, h("button", { type: "button", cls: "btn compact", onclick: () => addPhrase("", true) }, icon("plus"), "Add a phrase")),
        h("p", {}, "Without a phrase or a time, saying its name starts it.")),
      h("div", { cls: "field" }, h("div", { cls: "line between" }, h("b", {}, "Run at a set time"), timeOn), timed),
      h("fieldset", { cls: "field" }, h("legend", {}, "Steps, in order"), steps,
        h("div", { cls: "list" }, h("button", { type: "button", cls: "btn compact", onclick: () => steps.children.length < book.most_steps ? addStep({ do: "" }, true) : show(`A routine can have ${book.most_steps} steps.`) }, icon("plus"), "Add a step")),
        book.devices.length > 0 && h("details", { cls: "hint" }, h("summary", {}, "Names of your devices"), h("div", { cls: "tags" }, book.devices.map(d => h("span", { cls: "tag" }, d))))),
      speak.length > 0 && h("fieldset", { cls: "field" }, h("legend", {}, "At its set time, speak on"), h("div", { cls: "tags" }, speak.map(s => h("label", { cls: "check" }, s, s.value))), h("p", {}, "With none chosen, it speaks wherever it can. When you start it by voice, it answers where you are.")),
      whose.options.length > 1 && h("div", { cls: "field" }, h("label", { for: id.whose }, "Person and Google account"), h("div", {}, whose), h("p", {}, "A step that reads email or the calendar uses this person’s account. By voice, only they can start or change the routine."))),
    h("footer", {}, r && h("button", { type: "button", cls: "btn danger", onclick: async () => {
      if (!await confirmBox(`Delete ${r.name}?`, "This can’t be undone. To keep it for later, switch it off instead.", "Delete")) return;
      try { await api("DELETE", "routines/" + encodeURIComponent(r.id)); start = null; box.close(); toast(`${r.name} is deleted`); showRoutines(); } catch (e) { show(e.message); }
    } }, "Delete"), h("button", { type: "button", cls: "btn push", onclick: close }, "Cancel"), save));
  box.oncancel = e => { e.preventDefault(); close(); };
  box.showModal(); start = JSON.stringify(read());
  if (!r) name.focus();
}
$("new-routine").onclick = () => book && edit();

// ---- activity ----
let newest = null, oldest = null, longer = false, lastDay = "", asked = 0;
const query = before => new URLSearchParams({ before, words: $("find").value.trim(), by: $("by").value, ...($("place").value === "*" ? {} : { place: $("place").value }) });
async function showActivity(older = false) {
  const mine = ++asked, box = $("activity");
  let found;
  try { found = await api("GET", "activity?" + query(older === true ? oldest : "")); } catch (e) { return mine === asked && failed(box, e, showActivity); }
  if (mine !== asked) return;
  if ($("place").options.length === 1) $("place").append(...found.places.map(p => h("option", { value: p }, p)), h("option", { value: "" }, "This page"));
  $("activity-about").textContent = found.days ? `What was asked, and how the answer came about. Kept on this PC for ${found.days} day${found.days > 1 ? "s" : ""}.${found.full ? " Full details are on." : ""}` : "The log is switched off. You can switch it on under Settings.";
  longer = older === true;  // someone is looking further back
  if (!longer) { box.replaceChildren(); lastDay = ""; newest = found.entries[0]?.id ?? ""; }
  if (!found.entries.length && older !== true) {
    const filtered = $("find").value.trim() || $("by").value || $("place").value !== "*";
    box.append(h("div", { cls: "card blank" }, h("h2", {}, filtered ? "Nothing matches" : "Nothing here yet"), h("p", {}, filtered ? "Try other words, or show everything again." : found.days ? "Ask something, and it appears here with every step that was taken." : "Requests aren’t being written down.")));
  }
  for (const e of found.entries) {
    const at = new Date(e.at), day = dayOf(at);
    if (day !== lastDay) { box.append(h("h2", { cls: "day" }, day), h("div", { cls: "card entries" })); lastDay = day; }
    box.lastElementChild.append(entryRow(e, at));
    oldest = e.id;
  }
  $("more").hidden = !found.more;
}
async function newActivity() {  // only when nothing is open, so that it doesn't close what someone is reading
  if ($("activity").querySelector("details[open]") || $("ask").open || longer) return;
  const mine = asked;
  try { const found = await api("GET", "activity?" + query("")); if (mine === asked && (found.entries[0]?.id ?? "") !== newest) showActivity(); } catch {}
}
const BY = { rule: "Rule", model: "Model", routine: "Routine", timed: "Routine at its time", tried: "Routine, tried here", later: "Looked up in the background" };
const nameOf = tool => tool.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
function entryRow(e, at) {
  const heard = e.private ? h("span", { cls: "heard private" }, icon("lock"), e.routine || "Private request") : h("span", { cls: "heard" }, e.unknown ? e.routine || "Request from an unknown voice" : e.heard || e.routine || "(nothing)");
  const inside = h("div", { cls: "inside" });
  const row = h("details", { cls: "entry", ontoggle: () => { if (row.open && !inside.children.length) inside.append(...entryDetails(e)); } },
    h("summary", {}, h("time", { datetime: e.at }, timeOf(at)), heard, h("span", { cls: "secs total" }, secs(e.seconds)),
      h("div", { cls: "meta" }, h("span", {}, BY[e.by] || e.by), h("span", {}, e.place || (e.by === "timed" ? "No Echo chosen" : "This page")), (e.person || e.voice) && h("span", {}, e.person || "Voice not recognised"),
        e.tools.length > 0 && h("span", {}, e.tools.map(nameOf).join(", ")), e.stopped && h("span", {}, "Interrupted"), e.trouble && h("span", { cls: "bad" }, "Problem"))), inside);
  return row;
}
function whyText(e) {
  const routine = e.routine ? `the routine ${e.routine}` : "a routine";
  return { rule: "A rule in the code understood this, so the language model wasn’t used.",
    model: "No rule or routine fitted, so the language model decided what to do.",
    routine: e.routine ? `The words fitted ${routine}, so its steps were run.` : "This was about a routine.",
    timed: `It was time for ${routine}. Nobody asked for it.`, tried: `Someone pressed “Try it” for ${routine} on this page.`,
    later: "This took too long to wait for, so it went on by itself and said the answer later." }[e.by] || "";
}
function entryDetails(e) {
  const parts = [h("p", { cls: "why" }, whyText(e))];
  if (e.voice) parts.push(h("p", { cls: "small dim" }, "Whose voice, with how alike it was to each profile: ", e.voice.replace("->", "→")));
  if (e.private) parts.push(h("p", { cls: "small dim" }, "This touched email, the calendar or earlier conversations. Only the tools and times are written down, not the words."));
  if (e.unknown) parts.push(h("p", { cls: "small dim" }, "It didn’t recognise this voice. What an unknown voice says, and the answer, isn’t written down."));
  else if (e.held_back) parts.push(h("p", { cls: "small dim" }, "This conversation also covered email, the calendar or earlier conversations. What the model thought and said is left out, because it can repeat them."));
  if (e.trouble) parts.push(h("div", { cls: "notice bad" }, h("b", {}, "Problem"), h("span", {}, e.trouble)));
  const steps = e.steps.map((s, i) => stepRow(s, e, i === e.steps.length - 1)).filter(Boolean);
  if (steps.length) parts.push(h("ol", { cls: "trace" }, steps));
  const written = e.steps.some(s => s.said && e.said.includes(s.said));
  if (e.said && !written) parts.push(h("div", {}, h("b", {}, "Answer"), h("p", {}, e.said)));
  return parts;
}
function pairs(input) {
  try { const all = Object.entries(JSON.parse(input)); return all.length ? all.flatMap(([k, v]) => [h("dt", {}, k.replaceAll("_", " ")), h("dd", {}, typeof v === "string" ? v : JSON.stringify(v))]) : []; }
  catch { return [h("dt", {}, "given"), h("dd", {}, input)]; }
}
function stepRow(s, e, last) {
  const top = (title, more = "") => h("div", { cls: "top" }, h("b", {}, title), h("span", { cls: "secs" }, secs(s.seconds) + more));
  if (s.kind === "note") {
    const [, kind, words] = /^(do|ask|say): ([^]*)$/.exec(s.text) || [];
    return h("li", {}, h("div", { cls: "top" }, h("b", {}, kind ? `Step: ${KINDS[kind][0].toLowerCase()}` : s.text)), words && h("p", { cls: "dim" }, words));
  }
  if (s.kind === "tool") return h("li", { cls: "tool" + (s.failed ? " failed" : "") }, top(nameOf(s.name), s.together ? ", with others" : ""),
    s.input && h("dl", {}, pairs(s.input)), s.result && (s.result.length > 220 ? h("details", {}, h("summary", {}, "What came back"), h("div", { cls: "long" }, s.result)) : h("dl", {}, h("dt", {}, "result"), h("dd", {}, s.result))));
  return h("li", {}, top(last ? "The model answered" : "The model decided"),
    s.said && h("p", {}, s.said),
    s.thinking && h("details", {}, h("summary", {}, "What it was thinking"), h("div", { cls: "long" }, s.thinking), h("p", { cls: "small dim" }, "This is a clue, and not always the real reason. The tools and their results are certain.")));
}
$("more").onclick = () => showActivity(true);
$("by").onchange = $("place").onchange = () => showActivity();
let typing;
$("find").oninput = () => { clearTimeout(typing); typing = setTimeout(showActivity, 250); };
$("clear-activity").onclick = async () => {
  if (!await confirmBox("Clear the activity log?", "Everything in it is deleted from this PC. Conversations and routines stay as they are.", "Clear the log")) return;
  try { await api("DELETE", "activity"); toast("The log is empty"); } catch (e) { toast(e.message, true); }
  showActivity();
};

// ---- settings ----
let saved = null, changed = {};
const LEVELS = [["none", "None"], ["low", "Low"], ["medium", "Medium"], ["high", "High"]];
const player = new Audio();
let playing = null;  // the button of the sample that is playing
function hush() { player.pause(); if (playing) { playing.replaceChildren(icon("play")); playing = null; } }
player.onended = hush;
async function showVoices() {
  let found;
  try { found = await api("GET", "voices"); } catch (e) { return failed($("voices"), e, showVoices); }
  const about = h("p", {}, "Who you hear, on every Echo and on this page. Play a sample first: it doesn’t need a download. A voice that isn’t on this PC yet is downloaded from Hugging Face when you choose it, and then works without the internet.");
  const rows = found.voices.map(v => {
    const listen = h("button", { type: "button", cls: "icon-btn play", "aria-label": `Play a sample of ${v.name}`, title: "Play a sample", onclick: () => {
      const mine = playing === listen; hush();
      if (mine) return;
      playing = listen; listen.replaceChildren(icon("stop")); player.src = `/samples/${v.id}.mp3`;
      player.play().catch(e => { if (e.name !== "AbortError") { hush(); toast("The sample couldn’t be played.", true); } });
    } }, icon("play"));
    const now = v.id === found.now;
    const use = h("button", { type: "button", cls: "btn compact", "aria-label": `Use ${v.name}`, onclick: async () => {
      hush(); for (const b of $("voices").querySelectorAll(".btn")) b.disabled = true;
      use.textContent = v.here ? "Changing…" : "Downloading…";
      try { await api("PUT", "voices/" + v.id); toast(`It now speaks as ${v.name}`); } catch (e) { toast(e.message, true); }
      showVoices();
    } }, v.here ? "Use" : `Download and use`);
    return h("li", { cls: "voice-row" + (now ? " now" : "") }, listen, h("div", {}, h("b", {}, v.name), h("p", {}, v.about + (v.here ? "" : ` · ${v.megabytes} MB`))), now ? h("span", { cls: "tag on" }, "In use") : use);
  });
  hush();
  $("voices").replaceChildren(h("header", {}, h("h2", {}, "Speaking voice"), about), h("ul", { cls: "voice-list" }, rows));
}
async function showSettings() {
  if (!$("voices").children.length || !$("voices").querySelector(".btn:disabled")) showVoices();
  showPhone(); showTelegram();
  if (Object.keys(changed).length) return;  // keep what was being changed
  try { saved = await api("GET", "settings"); } catch (e) { return failed($("settings"), e, showSettings); }
  drawSettings();
}
// ---- reaching it from elsewhere ----
const FAR = ["Phone", "Telegram"];  // not Echos: they aren't part of "all"
function qrCode(squares, size = 4, edge = 4) {
  const code = h("canvas", { width: (squares.length + 2 * edge) * size, height: (squares.length + 2 * edge) * size, role: "img", "aria-label": "QR code with the same address" }), pen = code.getContext("2d");
  pen.fillStyle = "#fff"; pen.fillRect(0, 0, code.width, code.height); pen.fillStyle = "#000";
  squares.forEach((line, y) => [...line].forEach((x, i) => x === "1" && pen.fillRect((i + edge) * size, (y + edge) * size, size, size)));
  return code;
}

// ---- the phone app ----
async function showPhone(found) {
  const box = $("phone"), head = h("header", {}, h("h2", {}, "Phone app"), h("p", {}, "Your tasks, its questions and the chat on your phone, with alerts. Also away from home."));
  try { found ??= await api("GET", "phone"); } catch (e) { return box.replaceChildren(head, h("p", { cls: "notice bad" }, e.message)); }
  const doing = (method, path, body, said) => async e => {
    e.target.disabled = true;
    try { showPhone(await api(method, path, body)); if (said) toast(said); } catch (x) { toast(x.message, true); e.target.disabled = false; }
  };
  const row = (title, about, ...control) => h("div", { cls: "row tall" }, h("div", {}, h("b", {}, title), h("p", {}, about)), control);
  const ready = found.on && found.shared && found.address, trouble = found.trouble ? h("div", { cls: "notice bad" }, found.trouble) : "";
  const open = !found.public ? "" : h("div", { cls: "notice bad" }, h("b", {}, "This address is open to the whole internet"), h("span", {}, "Tailscale’s Funnel is on for it. The app refuses such visitors, but it isn’t needed. To switch it off, run: tailscale funnel reset"));
  if (!ready && !found.people.some(p => p.linked)) {
    const command = `tailscale serve --bg ${found.port}`;
    return box.replaceChildren(head, trouble, open, h("div", { cls: "notice" }, h("b", {}, "How it reaches your phone"),
      h("span", {}, "Over Tailscale, a free app that connects your own devices directly and encrypted. Only devices signed in to your Tailscale network can open the page. Alerts go through Apple’s or Google’s push service, encrypted.")),
      h("ol", { cls: "steps-to" }, h("li", { cls: found.on ? "done" : "" }, "Install Tailscale on this PC and on your phone, from tailscale.com, and sign in to the same account on both."),
        h("li", { cls: found.shared ? "done" : "" }, "On this PC, open a terminal and run: ", h("code", {}, command), " The first time, it gives you a web address where you allow it."), h("li", {}, "Come back here and press “Check again”. Then you can link your phone.")),
      h("div", { cls: "unit after" }, h("button", { type: "button", cls: "btn primary compact", onclick: doing("GET", "phone?again=true") }, "Check again"), h("span", { cls: "dim" }, !found.installed ? "Tailscale isn’t installed yet." : !found.on ? "Tailscale isn’t on." : !found.shared ? "The app isn’t shared yet." : "")));
  }
  const place = h("div", {});
  const link = p => async e => {
    e.target.disabled = true;
    try {
      const { address, minutes, squares } = await api("POST", "phone/link", { who: p.key });
      place.replaceChildren(h("div", { cls: "notice linking" }, qrCode(squares), h("div", {}, h("b", {}, `Scan this with ${p.key === "_home" ? "your" : p.name + "’s"} phone`),
        h("span", {}, "Tailscale has to be on there. Then open the page’s Share menu and choose “Add to Home Screen”."), h("span", {}, `The code works once, for ${minutes} minutes. Whoever opens it on your Tailscale network gets this list.`))));
      const until = Date.now() + minutes * 6e4, before = JSON.stringify(found.people);
      const look = setInterval(async () => {
        if (!place.isConnected || Date.now() > until) { clearInterval(look); return place.replaceChildren(); }
        const now = await api("GET", "phone").catch(() => null);
        if (now && JSON.stringify(now.people) !== before) { clearInterval(look); showPhone(now); toast("The phone is linked"); }
      }, 2000);
    } catch (x) { toast(x.message, true); }
    e.target.disabled = false;
  };
  const phones = n => n ? `Alerts go to ${n === 1 ? "one phone" : n + " phones"}.` : "No phone gets alerts yet: allow them in the app.";
  box.replaceChildren(head, trouble, open, ready ? "" : h("div", { cls: "notice bad" }, h("b", {}, "The app can’t be reached right now"), h("span", {}, !found.on ? "Tailscale isn’t on, on this PC." : `Tailscale doesn’t share it. Run: tailscale serve --bg ${found.port}`)), h("div", { cls: "rows" },
    found.people.map(p => row(p.name, p.linked ? `Linked to ${p.linked}. ${phones(p.phones)}` : "Not linked.",
      p.linked ? h("button", { type: "button", cls: "btn compact", onclick: doing("POST", "phone/unlink", { who: p.key }, "The phone isn’t linked any more") }, "Unlink")
        : h("button", { type: "button", cls: "btn compact", disabled: !ready, onclick: link(p) }, "Link a phone"))), place,
    row("Say what it is about", "Alerts show the task, question or answer itself, also on a locked phone. Without this they only say that something needs you.",
      toggle(found.details, "Say what it is about", doing("PUT", "phone", { details: !found.details }, "Saved"))),
    found.address && row("Address", "It opens only on your Tailscale network.", h("span", { cls: "address" }, found.address))));
}

// ---- Telegram ----
async function showTelegram(found) {
  const box = $("telegram");
  try { found ??= await api("GET", "telegram"); } catch (e) { return box.replaceChildren(h("header", {}, h("h2", {}, "Telegram"), h("p", {}, e.message))); }
  const doing = (method, path, body, said) => async e => {
    e.target.disabled = true;
    try { showTelegram(await api(method, path, body)); toast(said); } catch (x) { toast(x.message, true); e.target.disabled = false; }
  };
  const row = (title, about, control) => h("div", { cls: "row tall" }, h("div", {}, h("b", {}, title), h("p", {}, about)), control);
  const head = h("header", {}, h("h2", {}, "Telegram"), h("p", {}, "Optional: another way to ask questions, see your tasks and get messages when you are away. It isn’t as private as the phone app."));
  if (!found.bot) {
    const id = newId(), token = h("input", { type: "password", id, autocomplete: "off", spellcheck: "false", maxlength: 100, placeholder: "The bot’s token" });
    const connect = h("button", { type: "submit", cls: "btn primary compact" }, "Connect");
    return box.replaceChildren(h("details", { cls: "fold", open: !!found.trouble }, h("summary", {}, h("h2", {}, "Telegram"), h("span", {}, "Optional, and less private than the phone app")), found.trouble && h("div", { cls: "notice bad" }, found.trouble), h("div", { cls: "notice" }, h("b", {}, "What passes through Telegram"),
      h("span", {}, "Chats with a bot aren’t end-to-end encrypted. What you ask there and what it answers, also about your email and calendar, passes through Telegram’s servers and stays in the chat. Without Telegram, none of it leaves this PC that way.")),
      h("ol", { cls: "steps-to" }, h("li", {}, "In Telegram, open a chat with @BotFather. Check that it has the blue tick."), h("li", {}, "Send /newbot and follow its questions. The name is up to you."),
        h("li", {}, "Copy the token that it shows, and paste it here. It is a password: anyone who has it can use your bot.")),
      h("form", { cls: "unit", onsubmit: async e => {
        e.preventDefault(); connect.disabled = true;
        try { showTelegram(await api("PUT", "telegram", { token: token.value })); toast("The bot is connected. Now link your account."); } catch (x) { toast(x.message, true); connect.disabled = false; }
      } }, h("label", { for: id, cls: "unseen" }, "The bot’s token"), token, connect)));
  }
  const place = h("div", {});
  const link = p => async e => {
    e.target.disabled = true;
    try {
      const { address, minutes, squares } = await api("POST", "telegram/link", { who: p.key });
      place.replaceChildren(h("div", { cls: "notice linking" }, qrCode(squares), h("div", {}, h("b", {}, `Scan this with ${p.key === "_home" ? "your" : p.name + "’s"} phone, then press Start`),
        h("span", {}, `It works once, for ${minutes} minutes. Whoever opens it gets this list, so don’t send it to anyone.`), h("a", { href: address, target: "_blank", rel: "noreferrer" }, "Or open it in Telegram on this PC"))));
      const until = Date.now() + minutes * 6e4, before = JSON.stringify(found.people);
      const look = setInterval(async () => {
        if (!place.isConnected || Date.now() > until) { clearInterval(look); return place.replaceChildren(); }
        const now = await api("GET", "telegram").catch(() => null);
        if (now && JSON.stringify(now.people) !== before) { clearInterval(look); showTelegram(now); toast("The account is linked"); }
      }, 2000);
    } catch (x) { toast(x.message, true); }
    e.target.disabled = false;
  };
  box.replaceChildren(head, found.trouble && h("div", { cls: "notice bad" }, found.trouble), h("div", { cls: "rows" },
    found.people.map(p => row(p.name, p.linked ? `Linked to ${p.linked}.${p.blocked ? " They have blocked the bot, so nothing is sent." : ""}` : "Not linked.",
      p.linked ? h("button", { type: "button", cls: "btn compact", onclick: doing("POST", "telegram/unlink", { who: p.key }, "The account isn’t linked any more") }, "Unlink")
        : h("button", { type: "button", cls: "btn compact", onclick: link(p) }, "Link an account"))), place,
    row("Say what it is about", "Messages that it starts itself show the task, with buttons. Without this they only say that something needs you, and you press to see it.",
      toggle(found.details, "Say what it is about", doing("PUT", "telegram", { details: !found.details }, "Saved"))),
    row(`@${found.bot}`, "Disconnecting forgets the token and all links. What is in the chats stays in Telegram.",
      h("button", { type: "button", cls: "btn compact", onclick: async e => { if (await confirmBox("Disconnect Telegram?", "To use it again, you enter the token and link the accounts again.", "Disconnect")) doing("POST", "telegram/off", {}, "Telegram is disconnected")(e); } }, "Disconnect"))));
}

function drawSettings() {
  changed = {};
  const bar = h("div", { cls: "savebar", hidden: true }), message = h("span", { role: "status" }, "Unsaved changes");
  const set = (group, name, value) => {
    if (name === null) changed[group] = value; else (changed[group] ??= {})[name] = value;
    message.textContent = "Unsaved changes"; message.className = ""; bar.hidden = false;
  };
  const segments = (label, options, now, pick) => { const name = newId(); return h("div", { cls: "segments", role: "radiogroup", "aria-label": label }, options.map(([v, text]) => h("label", {}, h("input", { type: "radio", name, checked: v === now, onchange: () => pick(v) }), h("span", {}, text)))); };
  const row = (title, about, control, forId) => h("div", { cls: "row tall" }, h("div", {}, h(forId ? "label" : "b", { for: forId }, title), h("p", {}, about)), control);
  const group = (title, about, ...rows) => h("section", { cls: "card group" }, h("header", {}, h("h2", {}, title), about && h("p", {}, about)), h("div", { cls: "rows" }, rows));
  const slider = (name, title, about) => {
    const id = newId(), [usual, low, high] = saved.limits[name], out = h("output", { for: id }, saved.voices[name].toFixed(2));
    const input = h("input", { type: "range", id, min: low, max: high, step: 0.01, value: saved.voices[name], oninput: () => { out.textContent = Number(input.value).toFixed(2); set("voices", name, Number(input.value)); } });
    return row(title, `${about} Usually ${usual.toFixed(2)}.`, h("div", { cls: "unit" }, input, out), id);
  };
  const numeric = (id, value, [, low, high], unit, pick) => h("div", { cls: "unit" }, h("input", { type: "number", id, min: low, max: high, step: 1, value, oninput: e => pick(e.target.value === "" ? null : Number(e.target.value)) }), unit);
  const seconds = (name, title, about) => { const id = newId(); return row(title, `${about} Usually ${saved.limits[name][0]}.`, numeric(id, saved.voices[name], saved.limits[name], "seconds", v => set("voices", name, v)), id); };

  const home = saved.home, place = { find: newId(), town: newId(), lat: newId() };
  const town = h("input", { type: "text", cls: "town", id: place.town, value: home?.city ?? "", autocomplete: "off", maxlength: 60 });
  const lat = h("input", { type: "number", cls: "spot", id: place.lat, step: "any", min: -90, max: 90, value: home?.latitude ?? "", "aria-label": "Latitude" });
  const lon = h("input", { type: "number", cls: "spot", step: "any", min: -180, max: 180, value: home?.longitude ?? "", "aria-label": "Longitude" });
  const setHome = () => set("home", null, !town.value.trim() && lat.value === "" && lon.value === "" ? null : { city: town.value.trim(), latitude: lat.value === "" ? null : Number(lat.value), longitude: lon.value === "" ? null : Number(lon.value) });
  town.oninput = lat.oninput = lon.oninput = setHome;
  const matches = h("div", { cls: "matches", role: "status" });
  const search = h("input", { type: "text", cls: "address", id: place.find, placeholder: "Address, town or postal code", autocomplete: "off", maxlength: 200, onkeydown: e => { if (e.key === "Enter") { e.preventDefault(); look.click(); } } });
  const pick = async f => {  // saved at once, without the other changes on the page: they wait for Save changes
    saved = await api("PUT", "settings", { home: { city: f.city, latitude: f.latitude, longitude: f.longitude } });
    town.value = saved.home.city; lat.value = saved.home.latitude; lon.value = saved.home.longitude; search.value = "";
    delete changed.home; if (!Object.keys(changed).length) bar.hidden = true;
    matches.replaceChildren(h("p", {}, h("b", {}, "Position saved for: "), f.label)); toast("Your home is saved");
  };
  const look = h("button", { type: "button", cls: "btn compact", onclick: async () => {
    look.disabled = true; matches.replaceChildren();
    try {
      const { found } = await api("POST", "address", { text: search.value });
      const one = await chooseBox(found.length > 1 ? "Which one is your home?" : "Is this your home?", "Found on OpenStreetMap. If it isn’t here, try again with the town and the postal code.", found);
      if (one) await pick(one);
    } catch (e) { toast(e.message, true); }
    look.disabled = false;
  } }, "Find");

  const save = h("button", { type: "submit", cls: "btn primary" }, "Save changes"), days = newId(), minutes = newId(), times = newId();
  bar.append(message, h("button", { type: "button", cls: "btn quiet", onclick: drawSettings }, "Undo"), save);
  $("settings").replaceChildren(
    group("Thinking", "How long the model thinks before it answers. More can help with harder questions, but you wait longer. Rules, such as “lights off”, never wait for it.",
      row("Questions", "When someone is waiting for an answer. Low adds about a second.", segments("Thinking for questions", LEVELS, saved.thinking.questions, v => set("thinking", "questions", v))),
      row("Timed routines", "Nobody is waiting, so it can take its time.", segments("Thinking for timed routines", LEVELS, saved.thinking.timed_routines, v => set("thinking", "timed_routines", v)))),
    group("Looking things up", "For some questions it opens web pages and follows their links. If that takes longer than about 15 seconds, it goes on in the background and tells you the answer later.",
      row("Look things up for at most", "After this time it tells you what it has found so far. For a task it may take twice as long.", numeric(minutes, saved.research_minutes, saved.limits.research_minutes, "minutes", v => set("research_minutes", null, v)), minutes)),
    group("Email and calendar looks", "At these times it looks for news about your tasks. It is on for everyone who has connected Google. Switch it off for a person at the bottom of the Tasks page.",
      row("Look at", "One to six times a day, separated by commas. It also looks shortly before a routine that tells what’s new.", h("div", { cls: "unit" }, h("input", { type: "text", id: times, value: saved.assistant.look_times.join(", "), autocomplete: "off", maxlength: 60, oninput: e => set("assistant", "look_times", e.target.value.split(/[,\s]+/).filter(Boolean).map(x => x.replace(/^(\d):/, "0$1:"))) })), times),
      row("Thinking", "How long it thinks about each email. Nobody waits for it, but more takes longer and keeps the graphics card busy.", segments("Thinking for email", LEVELS, saved.assistant.thinking, v => set("assistant", "thinking", v))),
      row("Messages", "It starts a message only between these times. They go to the phone app or to Telegram, whichever you have linked above.", h("div", { cls: "unit" }, [0, 1].map(i => h("input", { type: "time", "aria-label": i ? "Until" : "From", value: saved.assistant.message_window[i], onchange: e => { const w = [...(changed.assistant?.message_window || saved.assistant.message_window)]; w[i] = e.target.value; set("assistant", "message_window", w); } }))))),
    group("Time and place", "",
      row("Clock", "How times are said and shown.", segments("Clock", [[12, "3:05 PM"], [24, "15:05"]], saved.clock, v => set("clock", null, v))),
      row("Find your home", "With your address, it can tell which shop is nearest. Find sends what you type to OpenStreetMap, once. Only the position is saved, not the address. A town or postal code works too, less exactly.", h("div", { cls: "finder" }, h("div", { cls: "unit" }, search, look), matches), place.find),
      row("Town", "What it calls your home town when it speaks.", h("div", { cls: "unit" }, town), place.town),
      row("Position", "Latitude and longitude. The exact position stays on this PC, for working out distances. The weather and map services get it rounded to about a kilometre.", h("div", { cls: "unit" }, lat, lon), place.lat)),
    group("Voice profiles", "How sure it has to be about who is speaking. Only used when there are voice profiles.",
      slider("match", "Score for a match", "Higher is stricter: fewer mix-ups, but it recognises you less often."),
      slider("mismatch", "Score for someone else", "Below this, a voice in the middle of a conversation counts as another person."),
      seconds("same_person_seconds", "Keep trusting the same voice", "After a clearly recognised sentence, short ones count as the same person for this long."),
      seconds("forget_unknown_seconds", "Forget an unknown voice", "How long after its last answer the conversation of a voice it doesn’t know is forgotten.")),
    group("Activity log", "",
      row("Keep it for", `What was asked and how it was answered, on this PC only. 0 keeps nothing and deletes what is there. At most ${saved.limits.activity_days[2]} days.`, numeric(days, saved.activity_days, saved.limits.activity_days, "days", v => set("activity_days", null, v)), days),
      row("Full details, for debugging", "Also keeps the words, thinking and tool results of requests about email, the calendar and earlier conversations, and of unknown voices. They are saved as plain text on this PC until the log is cleared or its days are up, also if you switch this off. This goes for everyone who talks to it, so let them know.",
        toggle(saved.activity_full_details, "Full details, for debugging", e => set("activity_full_details", null, e.target.checked)))),
    h("p", { cls: "small dim" }, "Keys, passwords and Google sign-ins aren’t shown here. The rest of the settings are in settings.json, and need a restart."), bar);
  $("settings").onsubmit = async e => {
    e.preventDefault();
    if (bar.hidden) return;
    save.disabled = true;
    try { saved = await api("PUT", "settings", changed); clock24 = saved.clock === 24; drawSettings(); toast("Settings are saved"); }
    catch (x) { message.textContent = x.message; message.className = "wrong"; }
    save.disabled = false;
  };
}

// ---- status ----
const listed = names => names.length < 2 ? names.join("") : names.slice(0, -1).join(", ") + " and " + names.at(-1);
async function showStatus() {
  let s;
  try { s = await api("GET", "status"); } catch (e) { return failed($("status-body"), e, showStatus); }
  const row = (title, about, mark, text) => h("div", { cls: "row" }, h("div", {}, h("b", {}, title), about && h("p", {}, about)), h("span", { cls: "state " + mark }, text));
  const group = (title, ...rows) => h("section", { cls: "card group" }, h("header", {}, h("h2", {}, title)), h("div", { cls: "rows" }, rows));
  const up = Math.max(0, s.now - s.started), ran = up < 3600 ? `${Math.max(1, Math.round(up / 60))} min` : up < 172800 ? `${Math.round(up / 3600)} hours` : `${Math.round(up / 86400)} days`;
  const on = s.services, google = on.google_people.length ? `For ${listed(on.google_people)}.${on.google_page ? ` This page uses ${on.google_page}’s account.` : ""}` : on.google_shared ? "One account for everyone." : "Run Connect Google on the PC to connect it.";
  const kinds = { light: "Lights", plug: "Plugs", fan: "Fans", "fan light": "Fan lights" };
  const service = (title, about, ok) => row(title, about, ok ? "good" : "", ok ? "Set up" : "Not set up");
  const count = (title, about, n) => h("div", { cls: "row" }, h("div", {}, h("b", {}, title), about && h("p", {}, about)), h("b", { cls: "count" }, String(n)));
  $("status-body").replaceChildren(
    h("div", { cls: "two" }, h("div", { cls: "stack" },
      group("Running", row("Voice server", `Running for ${ran}`, "good", "Running"),
        row("Language model", s.model === "ready" ? "Muse Glimmer answers what the rules can’t" : s.model === "starting" ? "It is loading. This usually takes under a minute" : "Rules, timers and lights still work. Start it with Start Muse Glimmer.cmd", { ready: "good", starting: "warn", off: "bad" }[s.model], { ready: "Ready", starting: "Starting", off: "Not running" }[s.model])),
      group("People and plans", count("Voice profiles", !s.voices.ready ? "The voice recognition model isn’t installed" : s.voices.names.length ? listed(s.voices.names) : "Say “set up my voice profile” to an Echo", s.voices.names.length),
        count("Routines", "", s.routines), count("Timers running", "", s.timers), count("Reminders waiting", "", s.reminders))),
      h("div", { cls: "stack" }, group("Echos", s.echos.length ? s.echos.map(e => row(e.name, e.address, e.connected ? "good" : "bad", e.connected ? "Connected" : "Not connected")) : h("div", { cls: "row" }, h("p", {}, "No Echo is set up. You can use the Talk page."))),
      group("Services", service("Google", google, on.google_people.length || on.google_shared), row("Looks at email and calendar", s.looks.people.length ? `For ${listed(s.looks.people.map(p => p === "_home" ? "everyone" : p.replace(/-/g, " ").replace(/\b./g, c => c.toUpperCase())))}` : "You can switch it on at the bottom of the Tasks page", s.looks.people.length ? "good" : "", s.looks.people.length ? "On" : "Off"), service("Web search", "Tavily", on.web_search), service("Phone app", on.phone ? "" : "You can link it on the Settings page", on.phone), service("Telegram", on.telegram ? "" : "Optional. You can connect it on the Settings page", on.telegram), service("Hue bridge", "", on.hue), service("Fans", "", on.fans), service("Home location", "For the weather and nearby places", on.weather)))),
    group("Devices", s.devices.length ? Object.entries(kinds).map(([kind, title]) => [title, s.devices.filter(d => d.kind === kind).map(d => d.name).sort()]).filter(([, names]) => names.length)
      .map(([title, names]) => h("div", { cls: "row tall" }, h("div", {}, h("b", {}, title)), h("div", { cls: "tags" }, names.map(n => h("span", { cls: "tag" }, n))))) : h("div", { cls: "row" }, h("p", {}, "No lights or fans were found."))));
}

api("GET", "settings").then(s => { clock24 = s.clock === 24; }).catch(() => {}).finally(go);
