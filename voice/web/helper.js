// The chat in the corner, on every page. h, icon, api, toast and the pages come from app.js.
// What the model writes is only ever put in as text. Changes come as cards, made by the server from the change itself.

(() => {
let talkId = newTalk(), answering = null;
function newTalk() { return "c-" + [...crypto.getRandomValues(new Uint8Array(12))].map(n => n.toString(16).padStart(2, "0")).join(""); }
const TRIES = {
  talk: ["What can you help me with?", "Why was the last answer slow?", "Make a good night routine"],
  routines: ["Which routines could be faster?", "Make a good night routine", "Why didn’t my last routine work?"],
  activity: ["What happened with the last request?", "Why was the last answer slow?", "Did anything go wrong today?"],
  settings: ["Which settings make it answer faster?", "It often doesn’t recognise my voice", "What does full details do?"],
  status: ["Is everything working?", "How do I connect my calendar?", "What works without internet?"],
};

function openHelper(yes) {
  $("helper").hidden = !yes; document.body.classList.toggle("helping", yes);
  $("helper-open").setAttribute("aria-expanded", yes);
  if (yes) { suggest(); $("helper-text").focus(); } else { endVoice(); $("helper-open").focus(); }
}
$("helper-open").onclick = () => openHelper(true);
$("helper-close").onclick = () => openHelper(false);
$("helper").onkeydown = e => { if (e.key === "Escape") openHelper(false); };
function suggest() {  // fits the page that is open, until something is asked
  const box = $("helper-log");
  if (box.querySelector(".msg")) return;
  box.replaceChildren(h("div", { cls: "helper-start" }, h("p", {}, "Ask why something happened, how something works, or what you want to change."),
    h("div", { cls: "tries" }, TRIES[view].map(t => h("button", { type: "button", onclick: () => ask(t) }, t)))));
}
addEventListener("hashchange", suggest);

// A little of Markdown: paragraphs, lists, bold and code.
function inline(text) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map(p => /^\*\*[^*]+\*\*$/.test(p) ? h("b", {}, p.slice(2, -2)) : /^`[^`]+`$/.test(p) ? h("code", {}, p.slice(1, -1)) : p);
}
function written(text) {
  const out = []; let list = null, kind = "";
  for (const line of text.trim().split("\n")) {
    const item = line.match(/^\s*(?:([-*•])|(\d+)[.)])\s+(.*)$/);
    if (item) {
      const wanted = item[1] ? "ul" : "ol";
      if (!list || kind !== wanted) { list = h(wanted); kind = wanted; out.push(list); }
      list.append(h("li", {}, inline(item[3])));
    } else if (line.trim()) { list = null; out.push(h("p", {}, inline(line.replace(/^#+\s*/, "")))); }
  }
  return out;
}

const WAITS = ["Let me check.", "One moment.", "Let me have a look.", "Let me see."];
let waits = 0;
const atEnd = () => { const box = $("helper-log"); return box.scrollHeight - box.scrollTop - box.clientHeight < 80; };
const toEnd = () => { const box = $("helper-log"); box.scrollTop = box.scrollHeight; };

async function ask(text, turn = 0) {  // turn: read the answer aloud, as this turn of the voice server
  text = text.trim();
  if (!text) return;
  if (answering) { const old = answering; stopIt(); await old.over; if (turn && turn !== spokenTurn) return; }
  if (voice && !turn && connected && !replaced) return send({ type: "ask", text });  // it comes back as heard, with a turn
  const box = $("helper-log"), id = talkId, mine = answering = {}; mine.over = new Promise(done => { mine.done = done; });
  const aloud = (words, end = false, again = false) => { if (turn) send({ type: "say", turn, text: words, end, again }); };
  box.querySelector(".helper-start")?.remove();
  $("helper-new").hidden = false; sending(true);
  const reply = h("div", { cls: "msg agent" }), doing = h("p", { cls: "doing" }, h("i"), h("span", {}, "Thinking")), block = h("div", { cls: "turn" }, reply, doing);
  reply.hidden = true;
  box.append(h("div", { cls: "msg you" }, text), block); toEnd();
  let said = "", problem = "", told = false, held = "", spoke = false;  // held: not read aloud until it is clear that it is the answer
  const show = event => {
    const follow = atEnd();
    if (event.text) { if (spoke) aloud(event.text); else if ((held += event.text).length > 180) { spoke = true; aloud(held); } said += event.text; reply.hidden = !said.trim(); reply.replaceChildren(...written(said)); }
    if (event.tool && turn && !told && !spoke) { told = true; aloud(WAITS[waits++ % WAITS.length] + "\n"); }  // no long silence
    if (event.doing) { doing.lastChild.textContent = event.doing; if (spoke) aloud("\n"); }
    if (event.tool) { said = held = ""; spoke = false; reply.hidden = true; }  // it only said what it was going to look up
    if (event.gone) $("helper-log").querySelector(`.change[data-card="${event.gone}"]:not(.settled)`)?.replaced();
    if (event.card) block.insertBefore(cardFor(event.card, id), doing);
    if (event.again) { said = held = ""; spoke = false; aloud("", false, true); reply.hidden = true; block.querySelectorAll(".change").forEach(c => c.remove()); doing.lastChild.textContent = "Starting again, because the assistant was needed"; }
    if (event.error) problem = event.error;
    if (follow) toEnd();
  };
  try {
    const answer = await fetch("/api/helper/" + id, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, view, spoken: !!turn }) });
    if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).error || `Something went wrong (${answer.status}).`);
    const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader(); let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (rest + value).split("\n"); rest = lines.pop();
      if (id === talkId) lines.filter(Boolean).forEach(line => show(JSON.parse(line)));
    }
  } catch (e) { problem = e instanceof TypeError ? "The voice server isn’t answering. Is it running?" : e.message; }
  doing.remove(); aloud((spoke ? "" : held) + (problem ? "\n" + problem : ""), true); mine.done();
  if (answering !== mine) return;  // a new chat was started meanwhile
  const follow = atEnd();
  if (problem) block.append(h("div", { cls: "msg error", role: "alert" }, problem));
  else if (!said.trim() && !block.querySelector(".change")) block.append(h("p", { cls: "note" }, "Stopped."));
  if (follow) toEnd();
  const made = block.querySelectorAll(".change").length;  // for a screen reader, once it is finished
  $("helper-said").textContent = turn ? "" : problem || said + (made ? " A card with a change is ready. Apply and Cancel are below." : "");
  answering = null; sending(false);
}

const stopIt = () => api("POST", `helper/${talkId}/stop`).catch(() => {});

// ---- talking with it. The microphone and the sound are those of the Talk page, in talk.js ----
let voice = null, spokenTurn = 0, hearing = null, over = false;
const STATES = { listening: "Listening. Just talk", hearing: "Hearing you", thinking: "Thinking", speaking: "Speaking. Talk over it to interrupt", connecting: "Connecting", off: "Starting the microphone", muted: "Muted", lost: "Disconnected. Trying again", replaced: "Voice is in use in another tab" };
async function startVoice() {
  const mine = voice = { ownMic: !mic, wasMuted: muted };
  aside = {
    state: s => { $("helper-voice").dataset.state = s; $("helper-voice").querySelector("span").textContent = STATES[s] || s; $("helper-hush").hidden = s !== "speaking" && s !== "thinking"; },
    partial: m => { if (!m.text) { hearing?.remove(); hearing = null; return; } if (!hearing) { $("helper-log").querySelector(".helper-start")?.remove(); hearing = h("div", { cls: "msg you partial" }); $("helper-log").append(hearing); } hearing.textContent = m.text; toEnd(); },
    interrupt: m => { over ||= m.spoken;  if (answering) stopIt(); },
    heard: m => { hearing?.remove(); hearing = null; spokenTurn = m.turn; const cut = over; over = false; if (!settledBySaying(m, cut)) ask(m.text, m.turn); },
    error: text => { toast(text, true); endVoice(); },
    lost: () => { toast("Voice moved to the other tab. You can still type here."); endVoice(); },
  };
  $("helper-voice").hidden = false; $("helper-mic").setAttribute("aria-pressed", "true"); sendSettings();
  if (muted) $("mute").click();
  if (!mic) {
    $("helper-mic").disabled = true;
    await startMic();
    $("helper-mic").disabled = false;
    if (voice !== mine) { stopMic(); show(); return; }  // it was closed while the microphone started
  }
  if (!mic) endVoice(); else show();
}
function endVoice() {
  if (!voice) return;
  if (voice.ownMic && mic) stopMic();
  else if (voice.wasMuted && mic && !muted) $("mute").click();
  if (answering) stopIt();
  voice = aside = null; over = false; silence(); hearing?.remove(); hearing = null; sendSettings(); show();
  $("helper-voice").hidden = true; $("helper-mic").setAttribute("aria-pressed", "false");
}
$("helper-mic").onclick = () => voice ? endVoice() : startVoice();
$("helper-type").onclick = () => { endVoice(); field.focus(); };
$("helper-hush").onclick = () => { send({ type: "stop" }); if (answering) stopIt(); };
setInterval(() => $("helper-voice").style.setProperty("--level", Math.min(1, level * 6).toFixed(2)), 60);

// "Apply it" and "Cancel it" press the button, when it is all that was said and one card is open. Not when it was
// said over the answer, because then it could be the voice from the speaker.
function settledBySaying(m, cut) {
  const said = m.text.toLowerCase().replace(/[^a-z ]/g, "").trim(), open = document.querySelectorAll("#helper-log .change:not(.settled)");
  const press = /^(yes )?(please )?apply( it| that| the change)?( please)?$/.test(said) ? "primary" : /^(no )?(please )?cancel( it| that| the change)?( please)?$/.test(said) ? "quiet" : "";
  if (!press || !open.length) return false;
  $("helper-log").append(h("div", { cls: "msg you" }, m.text)); toEnd();
  const reply = text => { $("helper-log").append(h("div", { cls: "msg agent" }, text)); toEnd(); send({ type: "say", turn: m.turn, text, end: true }); };
  if (open.length > 1) reply("There is more than one card. Please press the button on the one you mean.");
  else if (cut) reply("I was still talking, so I’m not sure that was you. Please say it again.");
  else open[0].querySelector(".btn." + press).onclick().then(ok => reply(ok ? press === "primary" ? "It’s saved." : "Okay, nothing was changed." : "That couldn’t be saved."));
  return true;
}

// ---- a change that waits for a yes ----
function cardFor(card, id) {
  const buttons = h("div", { cls: "acts" }), box = h("article", { cls: "change", "aria-label": card.title }, h("h3", {}, card.title),
    h("dl", {}, card.rows.map(r => [h("dt", {}, r.name), h("dd", {}, r.old && h("del", {}, r.old), r.old && h("span", { cls: "to", "aria-hidden": "true" }, "→"), r.new ? h("ins", {}, r.new) : h("em", {}, "taken away"))])),
    card.note && h("p", { cls: "caution" }, card.note), buttons);
  let here = false;  // whether a key pressed the button. A button that is switched off loses the focus
  const settle = (text, ...more) => { here ||= box.contains(document.activeElement); box.classList.add("settled"); buttons.replaceChildren(h("span", { cls: "outcome", tabindex: "-1" }, text), ...more.filter(Boolean)); if (here) buttons.firstChild.focus(); };
  const go = h("button", { type: "button", cls: "btn compact primary", onclick: async () => {
    here = box.contains(document.activeElement); go.disabled = no.disabled = true;
    try {
      await api("POST", `helper/${id}/apply`, { card: card.id });
      const there = () => { if (view !== card.page) location.hash = card.page; else pointAt(card); };
      settle("Saved", view !== card.page && h("button", { type: "button", cls: "btn compact quiet", onclick: () => { there(); setTimeout(() => pointAt(card), 500); } }, "Show it"));
      box.classList.add("saved");
      if (view === card.page) await freshPage(card);
      else if (card.page === "settings") api("GET", "settings").then(s => { clock24 = s.clock === 24; if (view === "activity") showActivity(); }).catch(() => {});
      return true;
    } catch (e) { go.disabled = no.disabled = false; toast(e.message, true); return false; }
  } }, "Apply");
  const no = h("button", { type: "button", cls: "btn compact quiet", onclick: async () => { settle("Not changed"); await api("POST", `helper/${id}/cancel`, { card: card.id }).catch(() => {}); return true; } }, "Cancel");
  buttons.append(no, go); box.dataset.card = card.id;
  box.replaced = () => settle("Replaced by the card below");
  return box;
}
async function freshPage(card) {
  if (card.page === "settings" && Object.keys(changed).length) return toast("Saved. This page shows it after you save or undo your other changes.");
  await VIEWS[card.page]();
  pointAt(card);
}
function pointAt(card) {  // light up what changed
  const names = card.page === "settings" ? card.rows.map(r => r.on_page) : [card.rows.find(r => r.name === "Name")?.new || card.title.replace(/^(Change|New routine:|Delete) /, "")];
  const found = card.page === "settings" ? [...document.querySelectorAll("#settings .row, #voices")].filter(row => names.includes(row.querySelector("label, b, h2")?.textContent))
    : [...document.querySelectorAll("#routines .routine")].filter(r => names.includes(r.querySelector("h2")?.textContent));
  found.forEach(el => { el.classList.remove("lit"); void el.offsetWidth; el.classList.add("lit"); setTimeout(() => el.classList.remove("lit"), 4000); });
  found[0]?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

// ---- typing ----
function sending(yes) {
  const button = $("helper-send"), name = yes ? "Stop" : "Send";
  button.setAttribute("aria-label", name); button.title = name; button.replaceChildren(icon(yes ? "stop" : "send"));
}
const field = $("helper-text");
function grow() { field.style.height = "auto"; field.style.height = Math.min(field.scrollHeight + 2, 140) + "px"; }
field.oninput = grow;
field.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!answering) $("helper-form").requestSubmit(); } };
$("helper-form").onsubmit = e => {
  e.preventDefault();
  if (answering) { if (voice) send({ type: "stop" }); stopIt(); } else { const text = field.value; field.value = ""; grow(); ask(text); }
};
$("helper-new").onclick = () => {
  if (voice) send({ type: "stop" });
  api("DELETE", "helper/" + talkId).catch(() => {});
  talkId = newTalk(); answering = null; sending(false);
  $("helper-log").replaceChildren(); $("helper-new").hidden = true; suggest(); field.focus();
};
addEventListener("pagehide", () => fetch("/api/helper/" + talkId, { method: "DELETE", headers: { "Content-Type": "application/json" }, body: "{}", keepalive: true }).catch(() => {}));
})();
