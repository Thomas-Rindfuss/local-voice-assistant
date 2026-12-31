// The phone app. Everything it shows comes from the PC (voice/phone.py), and nothing is kept on the phone.
const $ = id => document.getElementById(id);
const installed = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
const apple = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const canAlert = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let me = null, home = null, homeSeen = "", view = "home", sheetTask = null, subscribed = false;

function h(tag, props, ...inside) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "cls") el.className = v; else if (k.startsWith("on")) el[k] = v; else if (k in el && typeof v !== "string") el[k] = v; else el.setAttribute(k, v);
  }
  el.append(...inside.flat(9).filter(x => x !== null && x !== undefined && x !== false && x !== "").map(x => x instanceof Node ? x : String(x)));
  return el;
}
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + name); svg.append(use); svg.setAttribute("aria-hidden", "true");
  return svg;
}
let toastEnd;
function toast(text) { $("toast").textContent = text; $("toast").classList.add("on"); clearTimeout(toastEnd); toastEnd = setTimeout(() => $("toast").classList.remove("on"), 3200); }

class Away extends Error {}  // the PC wasn't reached
async function api(method, path, body, raw = false) {
  let got;
  try {
    got = await fetch("/api/" + path, { method, headers: body === undefined ? {} : { "Content-Type": raw ? "application/octet-stream" : "application/json" }, body: body === undefined ? undefined : raw ? body : JSON.stringify(body), signal: AbortSignal.timeout(raw ? 60000 : 40000) });
  } catch { $("offline").hidden = false; throw new Away("Your PC can’t be reached. Is Tailscale on?"); }
  if ([502, 504].includes(got.status)) { $("offline").hidden = false; throw new Away("The assistant isn’t running on your PC."); }
  $("offline").hidden = true;
  const found = await got.json().catch(() => ({}));
  if (!got.ok) throw Object.assign(new Error(found.error || "That didn’t work."), { status: got.status });
  return found;
}
const doing = work => async e => {
  const button = e.currentTarget;
  button.disabled = true;
  try { await work(); } catch (x) { toast(x.message); }
  button.disabled = false;
};
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const ahead = n => { const d = new Date(); d.setDate(d.getDate() + n); return isoDay(d); };
function day(text) {
  const [y, m, d] = text.slice(0, 10).split("-").map(Number), then = new Date(y, m - 1, d), away = Math.round((then - new Date().setHours(0, 0, 0, 0)) / 864e5);
  if (Math.abs(away) <= 1) return ["Yesterday", "Today", "Tomorrow"][away + 1];
  return then.toLocaleDateString([], away > 1 && away < 7 ? { weekday: "long" } : { month: "short", day: "numeric" });
}
const clock = text => new Date(text).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : "";
function withLinks(text) {  // web addresses can be tapped, and always show where they go
  return text.split(/(https?:\/\/[^\s<>"]+[^\s<>".,;:!?)\]])/).map((part, i) => i % 2 ? h("a", { href: part, target: "_blank", rel: "noopener noreferrer" }, part) : part);
}
const out = (url, text) => /^https?:\/\//.test(url || "") ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text || new URL(url).hostname.replace(/^www\./, "")) : text || "";

// ---- the pages ----
function go(to) {
  view = to; document.body.dataset.view = to;
  for (const v of ["start", "home", "chat"]) $("view-" + v).hidden = v !== to;
  document.querySelector(".foot").hidden = to === "start"; $("options").hidden = to === "start";
  for (const b of document.querySelectorAll("nav button")) b.toggleAttribute("aria-current", b.dataset.go === to);
  $("title").textContent = { start: "Local Voice Assistant", home: "Tasks", chat: "Chat" }[to];
  if (to === "chat") { toEnd(); nowSeen(); } else if (to === "home") showHome();
}
for (const b of document.querySelectorAll("nav button")) b.onclick = () => go(b.dataset.go);
async function follow(hash) {  // where an alert leads
  if (!me?.linked) return;
  history.replaceState(null, "", "/");
  if (hash === "#chat") return go("chat");
  $("sheet").close(); go("home");
  const number = Number(/^#task=(\d+)$/.exec(hash)?.[1]);
  if (number) { await showHome(); const task = [...home?.tasks || [], ...home?.finished || []].find(t => t.id === number); if (task) openTask(task); }
}

function showStart(title, text, ...more) { go("start"); $("view-start").replaceChildren(h("div", { cls: "card" }, h("b", {}, title), h("p", {}, text), ...more)); }

// ---- alerts ----
const subscription = async () => canAlert ? (await navigator.serviceWorker.ready).pushManager.getSubscription() : null;
async function alertsOn() {
  const asked = Notification.requestPermission();  // straight from the tap, or an iPhone refuses it
  if (await asked !== "granted") throw new Error("Alerts are blocked. You can allow them in the phone’s Settings, under Notifications.");
  const worker = await navigator.serviceWorker.ready, key = Uint8Array.from(atob(me.push.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  await (await worker.pushManager.getSubscription())?.unsubscribe();
  await api("POST", "alerts", { on: (await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key })).toJSON() });
  subscribed = true; toast("Alerts are on"); showSetup();
}
async function alertsOff() {
  const sub = await subscription();
  if (sub) { await api("POST", "alerts", { off: sub.endpoint }); await sub.unsubscribe(); }
  subscribed = false; showSetup();
}
async function checkAlerts() {  // the PC may have forgotten this phone, or changed its key
  const sub = canAlert && Notification.permission === "granted" && await subscription();
  const key = sub && btoa(String.fromCharCode(...new Uint8Array(sub.options.applicationServerKey || []))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  subscribed = !!sub && key === me.push;
  if (subscribed) await api("POST", "alerts", { on: sub.toJSON() }).catch(() => {});
}
function showSetup() {
  $("setup").replaceChildren(...[
    apple && !installed && h("div", { cls: "card" }, h("b", {}, "Put it on your Home Screen"), h("p", {}, "In Safari, tap Share, then “Add to Home Screen”. Open it from there: only then can it send you alerts.")),
    canAlert && (installed || !apple) && !subscribed && !localStorage.noAlerts && h("div", { cls: "card" }, h("b", {}, "Get alerts on this phone"), h("p", {}, "For your timers and reminders, and when something needs you. They don’t say what it is about, unless you choose that on the PC."),
      h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: doing(alertsOn) }, "Allow alerts"), h("button", { cls: "btn", onclick: () => { localStorage.noAlerts = 1; showSetup(); } }, "Not now"))),
  ].filter(Boolean));
}
$("options").onclick = () => {
  const flip = (title, about, on, change) => { const b = h("button", { cls: "toggle", role: "switch", "aria-checked": String(on), "aria-label": title, onclick: async () => { b.disabled = true; try { await change(b.getAttribute("aria-checked") !== "true"); b.setAttribute("aria-checked", String(b.getAttribute("aria-checked") !== "true")); } catch (e) { toast(e.message); } b.disabled = false; } }); return h("div", { cls: "switch" }, h("div", {}, h("b", {}, title), h("span", { cls: "dim small" }, about)), b); };
  openSheet("Options", canAlert && (installed || !apple) ? flip("Alerts on this phone", "For timers, reminders and what needs you.", subscribed, on => on ? alertsOn() : alertsOff()) : h("p", { cls: "dim" }, "For alerts, open the app from your Home Screen."),
    flip("Read answers aloud", "In the chat, while the app is open.", !!localStorage.aloud, async on => { if (on) { speaker(); localStorage.aloud = 1; } else { delete localStorage.aloud; hush(); } }),
    h("p", { cls: "dim small" }, `Linked${me.name ? ` to ${me.name}` : ""} as ${me.login}. Settings, routines and the activity log are only on the PC.`));
};

// ---- the first page: questions, news and tasks ----
async function showHome() {
  let found;
  try { found = await api("GET", "home"); } catch (e) {
    if (e.status === 403) return start();
    if (!home && !(e instanceof Away)) $("tasks").replaceChildren(h("p", { cls: "notice bad" }, e.message));
    return;
  }
  const text = JSON.stringify(found) + isoDay(new Date());
  home = found;
  if (text === homeSeen) return;
  homeSeen = text; drawHome();
}
function drawHome() {
  $("questions").replaceChildren(...home.questions.map(q => {
    const reply = yes => doing(async () => { const { yes: _, ...about } = { ...q, yes }; delete about.text; const r = await api("POST", "question", { ...about, yes }); toast(r.said); await showHome(); });
    return h("div", { cls: "card ask" }, h("b", {}, q.text), h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: reply(true) }, "id" in q ? "Yes, the same" : "Yes, it’s here"), h("button", { cls: "btn", onclick: reply(false) }, "id" in q ? "No, keep both" : "Not yet")));
  }));
  const fresh = [...home.tasks, ...home.finished].filter(t => t.fresh);
  $("news").replaceChildren(...[home.trouble && h("p", { cls: "notice bad" }, home.trouble), (home.news.length > 0 || fresh.length > 0) && h("section", { cls: "stack" },
    h("div", { cls: "head" }, h("h2", {}, "New"), h("button", { cls: "btn text", onclick: doing(async () => { await api("POST", "told", { tasks: Object.fromEntries(fresh.map(t => [t.id, t.news])), news: home.news.map(n => n.id) }); await showHome(); }) }, "Got it")),
    h("ul", { cls: "list" }, home.news.map(n => h("li", { cls: "plain" }, n.sender && h("p", { cls: "dim small" }, n.sender), h("p", {}, n.text))), fresh.map(taskRow)))].filter(Boolean));
  const old = $("tasks").querySelector("details")?.open;
  const groups = [["To do", t => t.state === "open"], ["Waiting for someone else", t => t.state === "waiting"], ["Later", t => t.state === "later"]].map(([name, fits]) => [name, home.tasks.filter(t => fits(t) && !t.fresh)]).filter(([, l]) => l.length);
  const finished = home.finished.filter(t => !t.fresh);
  $("tasks").replaceChildren(...[...groups.map(([name, list]) => h("section", { cls: "stack" }, h("h2", {}, name), h("ul", { cls: "list" }, list.map(taskRow)))),
    !home.tasks.length && h("p", { cls: "empty" }, "Nothing on your list."),
    finished.length > 0 && h("details", { open: !!old }, h("summary", {}, "Finished lately"), h("ul", { cls: "list" }, finished.map(taskRow)))].filter(Boolean));
  const again = sheetTask && $("sheet").open && [...home.tasks, ...home.finished].find(t => t.id === sheetTask.id);
  if (again && again.rev !== sheetTask.rev) openTask(again);
}
const isClosed = t => t.state === "done" || t.state === "dropped";
async function act(t, action, said, more = {}) {
  try { await api("PUT", "tasks/" + t.id, { action, rev: t.rev, ...more }); if (said) toast(said); return true; }
  catch (e) { toast(e.message); return false; }
  finally { await showHome(); }
}
function taskRow(t) {
  const closed = isClosed(t);
  return h("li", { cls: closed ? "closed" : "" },
    h("button", { cls: "tick" + (t.state === "done" ? " on" : ""), "aria-label": (closed ? "Put back: " : "Done: ") + t.title, onclick: e => { e.currentTarget.classList.toggle("on"); act(t, closed ? "open" : "done", closed ? "It is back on the list" : "Done").then(ok => ok || (homeSeen = "", showHome())); } }, h("i", {}, icon("check"))),
    h("button", { cls: "open", onclick: () => openTask(t) }, h("b", {}, t.title, t.fresh && h("span", { cls: "new", role: "img", "aria-label": "New" })), (t.question || t.now) && h("span", { cls: "dim" }, t.question || t.now),
      t.state === "later" ? h("span", { cls: "due" }, `Back ${day(t.look_again).toLowerCase()}`) : t.due_words && h("span", { cls: "due" + (t.due < isoDay(new Date()) ? " late" : "") }, cap(t.due_words))));
}
function openSheet(title, ...inside) {
  const box = $("sheet");
  sheetTask = null;
  box.replaceChildren(h("header", {}, h("h2", { id: "sheet-title" }, title), h("button", { cls: "icon-btn", "aria-label": "Close", onclick: () => box.close() }, icon("close"))), h("div", { cls: "inside" }, inside));
  if (!box.open) box.showModal();
  box.scrollTop = 0;
}
$("sheet").onclick = e => { if (e.target === $("sheet")) $("sheet").close(); };
$("sheet").onclose = () => { sheetTask = null; };
function openTask(t) {
  const closed = isClosed(t), box = $("sheet");
  const press = (label, action, said, more, primary) => h("button", { cls: "btn" + (primary ? " primary" : ""), onclick: doing(async () => { if (await act(t, action, said, more)) box.close(); }) }, label);
  const date = h("input", { type: "date", min: ahead(1), value: ahead(7), "aria-label": "Another day" });
  const later = h("section", { hidden: true }, h("h2", {}, "Hide it until"), h("div", { cls: "row" }, [["Tomorrow", 1], ["In 3 days", 3], ["Next week", 7]].map(([label, n]) => press(label, "later", "Hidden until " + day(ahead(n)).toLowerCase(), { until: ahead(n) }))),
    h("div", { cls: "row until" }, date, h("button", { cls: "btn", onclick: doing(async () => { if (!date.value) return date.focus(); if (await act(t, "later", "Hidden until " + day(date.value).toLowerCase(), { until: date.value })) box.close(); }) }, "Until this day")));
  const part = (title, ...inside) => h("section", {}, h("h2", {}, title), inside);
  openSheet(t.title,
    h("section", {}, h("p", { cls: "due" + (t.due && t.due < isoDay(new Date()) && !closed ? " late" : "") }, [{ waiting: "Waiting for someone else", later: t.look_again ? `Hidden until ${day(t.look_again).toLowerCase()}` : "Later", done: "Done", dropped: "Dropped" }[t.state], cap(t.due_words)].filter(Boolean).join(" · ")), t.now && h("p", {}, withLinks(t.now)), t.amount && h("p", { cls: "dim" }, `Amount: ${t.amount}`)),
    t.question && h("div", { cls: "card ask" }, h("b", {}, t.question), h("div", { cls: "row" }, closed ? [press("It is still open", "open", "It is back on the list", {}, true), press("Leave it closed", t.state, "Saved")]
      : [press("Yes, it is done", "done", "Done", {}, true), press("No, not yet", t.state === "later" ? "open" : t.state, "Saved")])),
    h("div", { cls: "row" }, closed || t.state === "later" ? press("Put it back", closed ? "open" : "back", "It is back on the list", {}, true)
      : [press("Done", "done", "Done", {}, true), h("button", { cls: "btn", onclick: () => { later.hidden = !later.hidden; } }, "Later"), press("Drop", "dropped", "Dropped")]), later,
    t.finds.length > 0 && part("Options", h("ul", { cls: "lines" }, t.finds.map(f => h("li", {}, h("span", {}, out(f.link, f.what), f.chosen && h("b", {}, " (chosen)")), f.detail && h("span", { cls: "dim small" }, f.detail))))),
    t.artifacts.length > 0 && part("Reports and notes", [...t.artifacts].reverse().map(a => h("details", {}, h("summary", {}, a.title), h("div", { cls: "stack" }, a.text && a.text !== a.title && h("p", {}, withLinks(a.text)),
      a.points?.length > 0 && h("ul", { cls: "lines" }, a.points.map(p => h("li", {}, h("span", {}, p.text, " ", p.link && out(p.link))))), a.missing && h("p", { cls: "dim small" }, "Not found or not sure: " + a.missing), a.link && h("p", {}, out(a.link)))))),
    (t.done_when || t.numbers.length > 0) && part("Details", t.done_when && h("p", {}, `Finished when: ${t.done_when}`), t.numbers.length > 0 && h("p", {}, `Numbers: ${t.numbers.join(", ")}`)),
    h("details", {}, h("summary", {}, "History"), h("ul", { cls: "lines" }, [...t.history].reverse().map(e => h("li", {}, h("span", {}, e.what), h("span", { cls: "dim small" }, `${day(e.at)}, ${clock(e.at)}${e.email ? `, from an email of ${e.email.sender}` : ""}`))))),
    h("button", { cls: "btn", onclick: () => { box.close(); go("chat"); $("words").value = `About “${t.title}”: `; fit(); $("words").focus(); } }, "Ask about it in the chat"));
  sheetTask = t;
  if (t.fresh) api("POST", "told", { tasks: { [t.id]: t.news }, news: [] }).then(showHome).catch(() => {});
}
let adding = null;
$("add").onsubmit = async e => {
  e.preventDefault();
  const title = $("add-title").value.trim(), button = $("add").querySelector("button");
  if (button.disabled) return;
  if (!title) return $("add-title").focus();
  if (adding?.title !== title) adding = { title, yours: mine() };  // the same number for another try, so that it isn't added twice
  button.disabled = true;
  try { await api("POST", "tasks", adding); adding = null; $("add-title").value = ""; toast("It is on your list"); await showHome(); } catch (x) { toast(x.message); }
  button.disabled = false;
};

// ---- the chat ----
let boot = "", version = 0, messages = [], sending = [], seenUp = 0, polling = null, drawn = new Map(), readUp = null;
const visible = () => document.visibilityState === "visible";
async function listen() {  // holds a request open for news, as long as the app is on the screen
  if (polling || !me?.linked) return;
  const mine = polling = new AbortController();
  while (polling === mine && visible()) {
    const once = new AbortController(), end = setTimeout(() => once.abort(), 40000);
    mine.signal.onabort = () => once.abort();
    try {
      const got = await fetch("/api/chat?" + new URLSearchParams({ boot, since: version }), { signal: once.signal });
      if (polling !== mine) return;
      if (got.status === 403) { polling = null; return start(); }
      if (!got.ok) throw new Error();
      const found = await got.json();
      if (polling !== mine) return;
      take(found); $("offline").hidden = true;
    } catch {
      if (polling !== mine) return;
      $("offline").hidden = false;
      await new Promise(r => setTimeout(r, 2500));
    } finally { clearTimeout(end); }
  }
  if (polling === mine) polling = null;
}
function take(found) {
  if (found.boot !== boot) { messages = []; seenUp = 0; readUp = null; $("log").replaceChildren(); drawn.clear(); }
  boot = found.boot; version = found.version;
  const was = new Map(messages.map(m => [m.id, m.state]));
  for (const m of found.messages) { const i = messages.findIndex(x => x.id === m.id); if (i < 0) messages.push(m); else messages[i] = m; }
  messages = messages.filter(m => m.id >= found.first).sort((a, b) => a.id - b.id);
  sending = sending.filter(s => !messages.some(m => m.yours === s.yours));
  drawChat();
  if (readUp === null) readUp = Math.max(0, ...messages.map(m => m.id));  // what was there already isn't read aloud
  const finished = found.messages.filter(m => m.by === "it" && m.state === "done" && was.get(m.id) !== "done");
  for (const m of finished) if (m.id > readUp || was.get(m.id) === "working") { readUp = Math.max(readUp, m.id); if (localStorage.aloud && visible()) read(m); }
  for (const m of found.messages) if (was.get(m.id) === "working" && m.state !== "working") seenUp = Math.min(seenUp, m.id - 1);  // something newer was seen while it was being made
  if (finished.length) showHome();
  nowSeen();
}
const atEnd = () => { const m = document.querySelector("main"); return m.scrollHeight - m.scrollTop - m.clientHeight < 90; };
const toEnd = () => { const m = document.querySelector("main"); m.scrollTop = m.scrollHeight; };
function drawChat() {
  const stay = !atEnd(), log = $("log"), list = [...messages, ...sending.map(s => ({ ...s, id: "s" + s.yours, by: "you" }))], there = new Set(list.map(m => m.id));
  for (const [id, parts] of drawn) if (!there.has(id)) { parts.nodes.forEach(n => n.remove()); drawn.delete(id); }
  log.querySelector(".empty")?.remove();
  if (!list.length) log.append(h("div", { cls: "empty" }, h("p", {}, "Ask anything, typed or spoken, just as you would aloud."), h("div", { cls: "row" }, ["What’s new?", "What’s on my list?", "Turn off all lights"].map(t => h("button", { cls: "btn", onclick: () => say(t) }, t)))));
  for (const m of list) {
    const like = JSON.stringify([m.text, m.state, m.tasks, playing === m.id]), old = drawn.get(m.id);
    if (old?.like === like) { log.append(...old.nodes); continue; }
    const nodes = draw(m);
    if (old) { old.nodes[0].replaceWith(...nodes); old.nodes.slice(1).forEach(n => n.remove()); }
    log.append(...nodes);
    drawn.set(m.id, { like, nodes });
  }
  const working = messages.some(m => m.state === "working" || m.state === "waiting");
  $("send").replaceChildren(icon(working && !$("words").value.trim() ? "stop" : "send")); $("send").setAttribute("aria-label", working && !$("words").value.trim() ? "Stop" : "Send");
  if (!stay && view === "chat") toEnd();
}
function draw(m) {
  const dots = () => h("span", { cls: "dots", role: "img", "aria-label": "Working on it" }, h("i"), h("i"), h("i"));
  const bubble = h("div", { cls: ["msg", m.by, m.state].join(" ") }, m.text ? withLinks(m.text) : dots()), under = [];
  if (m.by === "you" && m.state === "failed") under.push("Not sent.", h("button", { onclick: () => resend(m.yours) }, "Try again"), h("button", { onclick: () => { sending = sending.filter(s => s.yours !== m.yours); drawChat(); } }, "Remove"));
  else if (m.by === "you" && m.state === "stopped") under.push("Stopped");
  else if (m.by !== "you" && m.state !== "working") {
    under.push(clock(m.at));
    if (m.state === "done") under.push(h("button", { onclick: () => playing === m.id ? hush() : read(m), "aria-label": playing === m.id ? "Stop reading" : "Read aloud" }, icon(playing === m.id ? "stop" : "play")));
    for (const n of m.tasks || []) { const t = [...home?.tasks || [], ...home?.finished || []].find(x => x.id === n); if (t) under.push(h("button", { onclick: () => openTask([...home.tasks, ...home.finished].find(x => x.id === n) || t) }, t.title)); }
  }
  return under.length ? [bubble, h("div", { cls: "under " + (m.by === "you" ? "you" : "") }, under)] : [bubble];
}
async function nowSeen() {
  const last = Math.max(0, ...messages.filter(m => m.by !== "you" && !["working", "waiting"].includes(m.state)).map(m => m.id));
  const looking = view === "chat" && visible() && !$("sheet").open;
  $("unseen").hidden = looking || last <= seenUp;
  if (!looking || last <= seenUp) return;
  const before = seenUp;
  seenUp = last; $("unseen").hidden = true;
  try { await api("POST", "seen", { up_to: last }); } catch { seenUp = before; }
}
const mine = () => crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(36).slice(2);
function say(text) {
  if (!text) return;
  if (localStorage.aloud) speaker();  // while a finger is on the screen: later the phone wouldn't let it speak
  hush(); go("chat");
  sending.push({ yours: mine(), text, state: "waiting" });
  drawChat(); toEnd(); resend(sending.at(-1).yours);
}
async function resend(yours) {
  const one = sending.find(s => s.yours === yours);
  if (!one) return;
  one.state = "waiting"; drawChat();
  try { await (one.sound ? api("POST", "voice?yours=" + yours, one.sound, true) : api("POST", "chat", { text: one.text, yours })); }
  catch (e) { const still = sending.find(s => s.yours === yours); if (still) { still.state = "failed"; drawChat(); } if (!(e instanceof Away)) toast(e.message); }
}
$("compose").onsubmit = async e => {
  e.preventDefault();
  if (recording) return finishRecording(true);
  const text = $("words").value.trim();
  if (text) { $("words").value = ""; fit(); return say(text); }
  if (messages.some(m => m.state === "working" || m.state === "waiting")) { hush(); try { await api("POST", "stop", {}); } catch (x) { toast(x.message); } }
};
$("words").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("compose").requestSubmit(); } };
function fit() { if (!CSS.supports("field-sizing", "content")) { $("words").style.height = "auto"; $("words").style.height = Math.min($("words").scrollHeight + 2, innerHeight * .34) + "px"; } }
$("words").oninput = () => { fit(); drawChat(); };
for (const field of [$("words"), $("add-title")]) { field.onfocus = () => { document.body.classList.add("typing"); if (field === $("words")) setTimeout(toEnd, 300); }; field.onblur = () => document.body.classList.remove("typing"); }

// ---- speaking to it ----
let recording = null;
const LONGEST = 58;
async function startRecording() {
  const button = $("mic");
  hush(); button.disabled = true; sounds("auto");
  let stream, ctx;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    ctx = new AudioContext();
    await ctx.audioWorklet.addModule("/mic.js");
    if (ctx.state === "suspended") await ctx.resume();
    const node = new AudioWorkletNode(ctx, "mic", { numberOfOutputs: 1 }), pieces = [];
    node.port.onmessage = e => pieces.push(e.data);
    ctx.createMediaStreamSource(stream).connect(node); node.connect(ctx.destination);  // it is silent, but without this some phones don't run it
    const began = Date.now(), tick = setInterval(() => { const s = Math.floor((Date.now() - began) / 1000); $("words").placeholder = `Listening… ${s} s`; if (s >= LONGEST) finishRecording(true); }, 250);
    recording = { stream, ctx, pieces, tick };
    $("words").placeholder = "Listening…"; $("words").disabled = true;
    button.replaceChildren(icon("close")); button.classList.replace("quiet", "live"); button.setAttribute("aria-label", "Throw away the recording");
    $("send").setAttribute("aria-label", "Send the recording"); $("send").replaceChildren(icon("send"));
  } catch (e) {
    stream?.getTracks().forEach(t => t.stop()); ctx?.close();
    toast(e.name === "NotAllowedError" ? "The microphone is blocked. Allow it in the phone’s settings." : "The microphone couldn’t start.");
  }
  button.disabled = false;
}
async function finishRecording(send) {
  if (!recording) return;
  const { stream, ctx, pieces, tick } = recording, rate = ctx.sampleRate;
  recording = null; clearInterval(tick); stream.getTracks().forEach(t => t.stop()); ctx.close();
  $("words").disabled = false; $("words").placeholder = "Ask anything";
  $("mic").replaceChildren(icon("mic")); $("mic").classList.replace("live", "quiet"); $("mic").setAttribute("aria-label", "Speak");
  drawChat();
  if (!send) return;
  const all = new Float32Array(pieces.reduce((n, p) => n + p.length, 0)); let at = 0;
  for (const p of pieces) { all.set(p, at); at += p.length; }
  if (all.length < rate / 3) return toast("That was too short. Tap the microphone, speak, then tap Send.");
  if (localStorage.aloud) speaker();
  const small = await smaller(all, rate), pcm = new Int16Array(small.length);
  for (let i = 0; i < small.length; i++) pcm[i] = Math.max(-1, Math.min(1, small[i])) * 32767;
  sending.push({ yours: mine(), text: "", state: "waiting", sound: pcm.buffer });
  drawChat(); toEnd(); resend(sending.at(-1).yours);
}
async function smaller(sound, rate) {  // to 16,000 samples a second, as the PC wants it
  const size = Math.floor(sound.length * 16000 / rate), work = new OfflineAudioContext(1, size, 16000), from = work.createBuffer(1, sound.length, rate), source = work.createBufferSource();
  from.copyToChannel(sound, 0); source.buffer = from; source.connect(work.destination); source.start();
  return (await work.startRendering()).getChannelData(0);
}
$("mic").onclick = () => recording ? finishRecording(false) : startRecording();

// ---- reading aloud ----
let loud = null, playing = null, source = null;
const sounds = type => { if (navigator.audioSession) navigator.audioSession.type = type; };  // so that an iPhone also reads aloud with its ringer off
function speaker() { sounds("playback"); loud ??= new AudioContext(); if (loud.state !== "running") loud.resume(); return loud; }
function hush() { const was = playing; playing = null; try { source?.stop(); } catch { /* it had ended */ } source = null; if (was) drawChat(); }
async function read(m) {
  hush(); playing = m.id; drawChat();
  const ctx = speaker(), get = async n => { const got = await fetch(`/api/sound/${m.id}/${n}`); return got.status === 200 ? ctx.decodeAudioData(await got.arrayBuffer()) : null; };
  try {
    let next = get(0);
    for (let n = 1; playing === m.id; n++) {
      const sound = await next;
      if (!sound || playing !== m.id) break;
      next = get(n); next.catch(() => {});
      await new Promise(done => { source = ctx.createBufferSource(); source.buffer = sound; source.connect(ctx.destination); source.onended = done; source.start(); });
    }
  } catch { if (playing === m.id) toast("It couldn’t be read aloud."); }
  if (playing === m.id) { playing = null; drawChat(); }
}

// ---- start ----
async function start() {
  const code = /^#link=([\w-]+)$/.exec(location.hash)?.[1];
  try {
    if (code) { history.replaceState(null, "", "/"); await api("POST", "link", { code }); }
    me = await api("GET", "me");
  } catch (e) {
    return showStart(e instanceof Away ? "Your PC can’t be reached" : "Not linked", e instanceof Away ? "Check that Tailscale is on, and that the PC is awake." : e.message, h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: () => location.reload() }, "Try again")));
  }
  if (!me.linked) return showStart("Link this phone", "On the PC, open the assistant’s page, then Settings, then Phone app. Press “Link a phone” and scan the code with this phone’s camera.",
    h("p", { cls: "dim small" }, `This phone is signed in to Tailscale as ${me.login}.`), h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: () => location.reload() }, "Try again")));
  const hash = location.hash;
  go("home"); listen();
  await checkAlerts().catch(() => {});
  showSetup();
  if (hash) follow(hash);
}
document.addEventListener("visibilitychange", () => {
  if (visible()) { if (me?.linked) { listen(); showHome(); nowSeen(); } else if (!me) start(); }
  else { polling?.abort(); polling = null; if (recording) finishRecording(false); }
});
$("sheet").addEventListener("close", nowSeen);
setInterval(() => { if (visible() && me?.linked && view === "home") showHome(); }, 30000);
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.addEventListener("message", e => typeof e.data?.go === "string" && follow(e.data.go));
}
start();
