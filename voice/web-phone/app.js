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
const UNDO_MS = 5000;
function toast(text, undo) {
  $("toast").replaceChildren(text, ...(undo ? [h("button", { onclick: () => { $("toast").classList.remove("on"); undo(); } }, "Undo")] : []));
  $("toast").classList.add("on"); clearTimeout(toastEnd); toastEnd = setTimeout(() => $("toast").classList.remove("on"), undo ? UNDO_MS : 3200);
}

class Away extends Error {}  // the PC wasn't reached
async function api(method, path, body, raw = false, last = false) {  // last: it arrives even if the app is closed now
  let got;
  try {
    got = await fetch("/api/" + path, { method, keepalive: last, headers: body === undefined ? {} : { "Content-Type": raw ? "application/octet-stream" : "application/json" }, body: body === undefined ? undefined : raw ? body : JSON.stringify(body), signal: AbortSignal.timeout(raw ? 60000 : 40000) });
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
  $("title").textContent = { start: "Local Personal Agent", home: "Tasks", chat: "Chat" }[to];
  if (to === "chat") { toEnd(); nowSeen(); } else if (to === "home") showHome();
}
for (const b of document.querySelectorAll("nav button")) b.onclick = () => go(b.dataset.go);
async function follow(hash) {  // where an alert leads
  if (!me?.linked) return;
  history.replaceState(null, "", "/");
  if (hash === "#chat") return go("chat");
  $("sheet").close();
  const number = Number(/^#task=(\d+)$/.exec(hash)?.[1]);
  const mail = Number(/^#draft=(\d+)$/.exec(hash)?.[1]);
  go(mail ? "chat" : "home");
  if (mail) return openDraft(mail);
  if (number) { await showHome(); const task = [...home?.tasks || [], ...home?.finished || []].find(t => t.id === number); if (task) openTask(task); }
}

function showStart(title, text, ...more) { go("start"); $("view-start").replaceChildren(h("div", { cls: "card" }, h("b", {}, title), h("p", {}, text), ...more)); }

// ---- alerts ----
const worker = () => Promise.race([navigator.serviceWorker.ready, new Promise((_, no) => setTimeout(() => no(new Error("The phone isn’t ready for alerts yet. Close the app completely, and open it again.")), 5000))]);  // without this it could wait forever
const subscription = async () => canAlert ? (await worker()).pushManager.getSubscription() : null;
async function alertsOn() {
  const asked = Notification.requestPermission();  // straight from the tap, or an iPhone refuses it
  if (await asked !== "granted") throw new Error("Alerts are blocked. You can allow them in the phone’s Settings, under Notifications.");
  await subscribe(); toast("Alerts are on"); showSetup();
}
async function subscribe() {
  const push = (await worker()).pushManager, key = Uint8Array.from(atob(me.push.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  await (await push.getSubscription())?.unsubscribe();
  await api("POST", "alerts", { on: (await push.subscribe({ userVisibleOnly: true, applicationServerKey: key })).toJSON() });
  subscribed = true;
}
async function alertsOff() {
  const sub = await subscription();
  if (sub) { await api("POST", "alerts", { off: sub.endpoint }); await sub.unsubscribe(); }
  subscribed = false; showSetup();
}
async function checkAlerts() {  // the PC may have forgotten this phone, or changed its key
  const sub = canAlert && Notification.permission === "granted" && await subscription();
  const key = sub && btoa(String.fromCharCode(...new Uint8Array(sub.options.applicationServerKey || []))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  subscribed = !!sub && (!key || key === me.push);  // some browsers don’t give the key
  if (subscribed) await api("POST", "alerts", { on: sub.toJSON() }).catch(() => {});
  else if (sub) await subscribe().catch(() => {});  // alerts were on here, and the PC was set up again. If the phone wants a tap for it, the button comes back
}
function showSetup() {
  $("setup").replaceChildren(...[
    apple && !installed && h("div", { cls: "card" }, h("b", {}, "Put it on your Home Screen"), h("p", {}, "In Safari, tap Share, then “Add to Home Screen”. Open it from there: only then can it send you alerts.")),
    canAlert && (installed || !apple) && !subscribed && !localStorage.noAlerts && h("div", { cls: "card" }, h("b", {}, "Get alerts on this phone"), h("p", {}, "For your timers and reminders, and when something needs you. They don’t say what it is about, unless you choose that on the PC."),
      h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: doing(alertsOn) }, "Allow alerts"), h("button", { cls: "btn", onclick: () => { localStorage.noAlerts = 1; showSetup(); } }, "Not now"))),
  ].filter(Boolean));
}
$("options").onclick = doing(async () => {
  me = await api("GET", "me").catch(() => me);
  const add = me.face && window.PublicKeyCredential && await api("GET", "passkey").catch(() => null);
  const flip = (title, about, on, change) => { const b = h("button", { cls: "toggle", role: "switch", "aria-checked": String(on), "aria-label": title, onclick: async () => { b.disabled = true; try { await change(b.getAttribute("aria-checked") !== "true"); b.setAttribute("aria-checked", String(b.getAttribute("aria-checked") !== "true")); } catch (e) { toast(e.message); } b.disabled = false; } }); return h("div", { cls: "switch" }, h("div", {}, h("b", {}, title), h("span", { cls: "dim small" }, about)), b); };
  openSheet("Options", canAlert && (installed || !apple) ? flip("Alerts on this phone", "For timers, reminders and what needs you.", subscribed, on => on ? alertsOn() : alertsOff()) : h("p", { cls: "dim" }, "For alerts, open the app from your Home Screen."),
    flip("Read answers aloud", "In the chat, while the app is open.", !!localStorage.aloud, async on => { if (on) { speaker(); localStorage.aloud = 1; } else { delete localStorage.aloud; hush(); } }),
    add && h("section", { cls: "stack" }, h("button", { cls: "btn", onclick: doing(async () => { await addFace(add); $("sheet").close(); }) }, "Set up Face ID for emails"), h("p", { cls: "dim small" }, "You approve each email that the assistant writes for you with it.")),
    h("p", { cls: "dim small" }, `Linked${me.name ? ` to ${me.name}` : ""} as ${me.login}. Settings, routines and the activity log are only on the PC.`));
});

// ---- an email that waits for an approval. What is shown is what the PC has saved, and Face ID signs exactly that ----
const bytes = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
const letters = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const noFace = x => x instanceof DOMException ? new Error(["NotAllowedError", "AbortError"].includes(x.name) ? "Not approved. Nothing was sent." : `The phone couldn’t do that (${x.name}).`) : x;
async function addFace(add) {  // add: from GET passkey, before the tap
  try {
    const made = await navigator.credentials.create({ publicKey: { challenge: bytes(add.challenge), rp: { id: location.hostname, name: "Local Personal Agent" }, user: { id: bytes(add.user), name: "Approve emails", displayName: "Approve emails" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }], authenticatorSelection: { authenticatorAttachment: "platform", residentKey: "preferred", userVerification: "required" }, timeout: 120000 } });
    await api("POST", "passkey", { id: letters(made.rawId), key: letters(made.response.getPublicKey()), client: letters(made.response.clientDataJSON) });
  } catch (x) { throw x instanceof DOMException ? new Error("Face ID wasn’t set up.") : x; }
  me.face = false; toast("Face ID is set up");
}
let draftOpen = null, draftTimer = null;  // what is on the screen, and when it is looked at again
function closeDraft() { draftOpen = null; clearTimeout(draftTimer); }
const onTheirWay = new Set();
async function onItsWay(d, going) {  // in the background. That it was sent is a line in the chat, so nothing needs to be closed
  closeDraft(); $("sheet").close(); toast("Sending…");
  if (onTheirWay.has(going)) return;
  onTheirWay.add(going);
  for (let state = ""; ;) {
    try { state = (await api("GET", "going/" + going)).state; } catch { /* the next try */ }
    if (state) {
      onTheirWay.delete(going); showHome();
      if (state === "sent") return toast(`Sent to ${d.name || d.to[0]}`);
      return $("sheet").open || recording ? toast("The email wasn’t sent. Look under Tasks.") : openDraft(d.id);  // it says why
    }
    await new Promise(r => setTimeout(r, 500));
  }
}
const ofDraft = (now, f, ms) => { if (draftOpen === now) { clearTimeout(draftTimer); draftTimer = setTimeout(f, ms); } };
async function openDraft(id, said, { quiet, kept } = {}) {  // quiet: it looks again by itself. kept: what they had typed when the email changed
  const was = draftOpen;
  let d, add = null;
  try { d = await api("GET", "drafts/" + id); if (!d.passkeys.length || d.may_add) add = await api("GET", "passkey"); }  // before the tap, because an iPhone asks for Face ID only right after one
  catch (x) {
    if (quiet && (draftOpen !== was || x.status !== 409)) return ofDraft(was, () => openDraft(id, "", { quiet }), 3000);
    toast(x.message); if (x.status === 409) { $("sheet").close(); showHome(); } return;
  }
  if (quiet) {  // in the meantime they may have closed it, or begun to do something
    if (draftOpen !== was || !was) return;
    if (was.busy() || d.working === "working" && was.like === JSON.stringify([d.version, d.working])) return ofDraft(was, was.look, 1500);
  }
  const again = e => { if (e.status === 409) openDraft(id, "", { kept: { words: comment.hidden ? "" : words.value, mail: edit.hidden ? null : { subject: subject.value, text: text.value, to: to.value } } }); throw e; };
  const post = (step, more) => api("POST", `drafts/${id}/${step}`, { version: d.version, ...more }).catch(again);
  const now = { like: JSON.stringify([d.version, d.working]), asking: false };
  const setUp = doing(async () => { now.asking = true; clearTimeout(draftTimer); try { await addFace(add); } finally { await openDraft(id); } });
  const approve = doing(async () => {
    let got;
    if (d.way === "allow") {  // Google's own page, and then back to this email. A link, because a phone opens another site only right after a tap
      const { url } = await post("allow");
      closeDraft();
      return openSheet("Allow sending first", h("p", {}, "Google hasn’t allowed the assistant’s sending program to send emails from your account yet. You do that once, on Google’s own page."),
        h("p", { cls: "dim" }, "It asks for two things: to send email, and to see your address. It can’t read your email. Google may say that the app isn’t verified. That is because it is your own: choose Advanced, then go on."),
        h("p", { cls: "dim" }, "Nothing is sent by this. Your email waits, and you check it again afterwards."),
        h("a", { cls: "btn primary link", href: url }, "Go to Google"), h("button", { cls: "btn", onclick: () => openDraft(id) }, "Not now"));
    }
    now.asking = true; clearTimeout(draftTimer);
    let done;
    try {
      got = await navigator.credentials.get({ publicKey: { challenge: bytes(d.challenge), rpId: location.hostname, allowCredentials: d.passkeys.map(p => ({ type: "public-key", id: bytes(p) })), userVerification: "required", timeout: 120000 } });
      done = await post("approve", { way: d.way, id: letters(got.rawId), about: letters(got.response.authenticatorData), signature: letters(got.response.signature), client: letters(got.response.clientDataJSON) });
    } catch (x) { if (x.status !== 409) await openDraft(id); throw noFace(x); }
    closeDraft(); showHome();
    if (done.going) return onItsWay(d, done.going);
    $("sheet").close(); toast("Approved as a trial. Nothing was sent.");
  });
  const words = h("textarea", { rows: 2, maxlength: 1000, placeholder: "Make it shorter, say Thursday instead…", "aria-label": "Your comment" });
  const comment = h("section", { cls: "stack", hidden: true }, words, h("button", { cls: "btn primary", onclick: doing(async () => { if (!words.value.trim()) return words.focus(); await post("comment", { words: words.value }); await openDraft(id); }) }, "Write a new version"));
  const to = h("input", { type: "email", value: d.to[0], "aria-label": "To", disabled: !!d.reply }), subject = h("input", { type: "text", value: d.subject, maxlength: 150, "aria-label": "Subject" }), text = h("textarea", { rows: 9, maxlength: 5000, "aria-label": "Text" }, d.text);
  const edit = h("section", { cls: "stack", hidden: true }, to, subject, text, h("button", { cls: "btn primary", onclick: doing(async () => { await post("edit", { to: to.value, subject: subject.value, text: text.value }); await openDraft(id, "Saved. Check it, and then approve it."); }) }, "Save the changes"));
  const show = (one, field) => () => { const on = one.hidden; comment.hidden = edit.hidden = true; one.hidden = !on; send.hidden = on || d.way === "off"; if (on) { field.focus(); one.scrollIntoView({ block: "nearest" }); } };
  const busy = d.working === "working";
  const send = !window.PublicKeyCredential ? h("p", { cls: "notice bad" }, "This phone can’t approve emails, because Face ID or a fingerprint isn’t possible here.")  // hidden while something is being changed, because it approves what is saved
    : h("button", { cls: "btn primary", onclick: d.passkeys.length ? approve : setUp }, d.passkeys.length ? "Send it" : "Set up Face ID to approve it");
  if (d.way === "off") send.hidden = true;
  const changed = d.before && (d.before.text !== d.text || d.before.subject !== d.subject || d.before.to.join() !== d.to.join());
  if (d.going) return onItsWay(d, d.going);
  openSheet("Email to approve", d.note && h("p", { cls: "notice" }, d.note), said && h("p", { cls: "notice" }, said), busy && h("p", { cls: "notice", role: "status" }, "Writing a new version…"), d.working && !busy && h("p", { cls: "notice bad" }, d.working),
    d.warnings.length > 0 && h("div", { cls: "notice bad" }, d.warnings.map(w => h("p", {}, w))),
    h("div", { cls: "card mail" }, h("p", { cls: "small" }, h("span", { cls: "dim" }, "From "), d.account), h("p", {}, h("span", { cls: "dim" }, "To "), h("b", {}, d.to.join(", ")), d.name && h("span", { cls: "dim" }, ` (${d.name})`)),
      h("p", {}, h("span", { cls: "dim" }, "Subject "), h("b", {}, d.subject)), h("div", { cls: "letter" }, d.text)),
    d.reply && h("details", {}, h("summary", {}, `Answers “${d.reply.subject}”`), h("div", { cls: "stack" }, h("p", { cls: "dim small" }, `From ${d.reply.from}, ${day(d.reply.at)}, ${clock(d.reply.at)}`), h("p", {}, d.reply.text))),
    changed && h("details", {}, h("summary", {}, "The version before"), h("div", { cls: "stack" }, h("p", { cls: "dim small" }, `To ${d.before.to.join(", ")}: ${d.before.subject}`), h("div", { cls: "letter" }, d.before.text))),
    !busy && h("div", { cls: "stack" }, send,
      h("div", { cls: "row" }, h("button", { cls: "btn", onclick: show(comment, words) }, "Comment"), h("button", { cls: "btn", onclick: show(edit, text) }, "Edit"),
        h("button", { cls: "btn", onclick: doing(async () => { await post("decline"); closeDraft(); $("sheet").close(); toast("Declined. The draft is deleted."); showHome(); }) }, "Decline")),
      comment, edit, d.passkeys.length > 0 && d.may_add && h("button", { cls: "btn text", onclick: setUp }, "Set up Face ID on this phone"),
      d.why && h("p", { cls: d.way === "off" ? "notice bad" : "dim small" }, d.why)));
  // It looks again while a new version is written, and when what the phone signs has become too old.
  now.busy = () => now.asking || !comment.hidden || !edit.hidden;
  now.look = () => { if (draftOpen !== now || !$("sheet").open) return; if (visible() && !now.busy()) return openDraft(id, "", { quiet: true }); ofDraft(now, now.look, 5000); };
  draftOpen = now;
  if (kept?.words) { words.value = kept.words; show(comment, words)(); }
  else if (kept?.mail) { subject.value = kept.mail.subject; text.value = kept.mail.text; if (!d.reply) to.value = kept.mail.to; show(edit, text)(); toast("The email has changed. What you typed is still here."); }
  ofDraft(now, now.look, busy ? 1500 : 240000);
}

// ---- the first page: questions, news and tasks ----
async function showHome() {
  let found;
  try { found = await api("GET", "home"); } catch (e) {
    if (e.status === 403) return start();
    if (!home && !(e instanceof Away)) $("tasks").replaceChildren(h("p", { cls: "notice bad" }, e.message));
    return;
  }
  if (swiping) return;  // the row under the finger stays; it looks again afterwards
  const text = JSON.stringify(found) + isoDay(new Date());
  home = found;
  if (text === homeSeen) return;
  homeSeen = text; drawHome(); drawChat();  // the emails in the chat that wait
}
function drawHome() {
  const still = list => list.filter(t => t.id !== removing?.t.id);
  home = { ...home, tasks: still(home.tasks), finished: still(home.finished) };
  $("questions").replaceChildren(...home.drafts.map(d => h("div", { cls: "card ask" }, h("b", {}, d.going ? `An email to ${d.name || d.to[0]} is being sent` : `An email to ${d.name || d.to[0]} is waiting for you`), h("p", { cls: "dim" }, d.subject), h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: doing(() => openDraft(d.id)) }, d.going ? "Look" : "Check it")))), ...home.questions.map(q => {
    const reply = yes => doing(async () => { const { yes: _, ...about } = { ...q, yes }; delete about.text; const r = await api("POST", "question", { ...about, yes }); toast(r.said); await showHome(); });
    return h("div", { cls: "card ask" }, h("b", {}, q.text), h("div", { cls: "row" }, h("button", { cls: "btn primary", onclick: reply(true) }, "id" in q ? "Yes, the same" : "Yes, it’s here"), h("button", { cls: "btn", onclick: reply(false) }, "id" in q ? "No, keep both" : "Not yet")));
  }));
  const fresh = [...home.tasks, ...home.finished].filter(t => t.fresh);
  $("todo").hidden = !(home.drafts.some(d => !d.going) || home.questions.length || home.news.length || fresh.length);
  $("news").replaceChildren(...[home.trouble && h("p", { cls: "notice bad" }, home.trouble), (home.news.length > 0 || fresh.length > 0) && h("section", { cls: "stack" },
    h("div", { cls: "head" }, h("h2", {}, "New"), h("button", { cls: "btn text", onclick: doing(async () => { await api("POST", "told", { tasks: Object.fromEntries(fresh.map(t => [t.id, t.news])), news: home.news.map(n => n.id) }); await showHome(); }) }, home.news.length + fresh.length > 1 ? "Clear all" : "Clear")),
    h("ul", { cls: "list" }, home.news.map(n => h("li", {},
      h("button", { cls: "tick", "aria-label": `Got it: ${n.text}`, onclick: e => { e.currentTarget.classList.add("on"); api("POST", "told", { tasks: {}, news: [n.id] }).catch(x => { toast(x.message); homeSeen = ""; }).then(showHome); } }, h("i", {}, icon("check"))),
      h("div", { cls: "open" }, n.sender && h("span", { cls: "dim small" }, n.sender), h("span", {}, n.text)))), fresh.map(taskRow)))].filter(Boolean));
  const old = $("tasks").querySelector("details")?.open;
  const groups = [["To do", t => t.state === "open"], ["Waiting for someone else", t => t.state === "waiting"], ["Later", t => t.state === "later"]].map(([name, fits]) => [name, home.tasks.filter(t => fits(t) && !t.fresh)]).filter(([, l]) => l.length);
  const finished = home.finished.filter(t => !t.fresh);
  $("tasks").replaceChildren(...[...groups.map(([name, list]) => h("section", { cls: "stack" }, h("h2", {}, name), h("ul", { cls: "list" }, list.map(taskRow)))),
    !home.tasks.length && h("p", { cls: "empty" }, "Nothing on your list."),
    !home.watches && h("section", { cls: "stack" }, h("h2", {}, "Keeping an eye on"), h("div", { cls: "card" }, h("p", {}, "I can’t read this list, so nothing in it is checked. If you start over, you have to add your checks again."), h("div", { cls: "row" }, h("button", { cls: "btn", onclick: doing(async () => { await api("POST", "watches/0", { action: "start over" }); await showHome(); }) }, "Start over")))),
    home.watches?.length > 0 && h("section", { cls: "stack" }, h("h2", {}, "Keeping an eye on"), h("ul", { cls: "list plain" }, home.watches.map(w => h("li", {}, h("button", { cls: "open", onclick: () => openWatch(w) }, h("b", {}, w.title), h("span", { cls: w.trouble ? "due late" : "dim" }, w.now)))))),
    finished.length > 0 && h("details", { open: !!old }, h("summary", {}, "Finished lately"), h("ul", { cls: "list" }, finished.map(taskRow)))].filter(Boolean));
  const again = sheetTask && $("sheet").open && [...home.tasks, ...home.finished].find(t => t.id === sheetTask.id);
  if (again && again.rev !== sheetTask.rev) openTask(again);
}
function openWatch(w) {  // it has no circle, so it can't be ticked off by mistake
  const press = (label, action, said, more = {}, cls = "") => h("button", { cls: "btn " + cls, onclick: doing(async () => { await api("POST", "watches/" + w.id, { action, ...more }); if (said) toast(said); $("sheet").close(); await showHome(); }) }, label);
  const address = h("input", { type: "url", placeholder: "https://", "aria-label": "Address of a page", autocapitalize: "off", autocomplete: "off" });
  const sure = h("div", { cls: "card ask", hidden: true }, h("b", {}, "Stop checking this?"), h("div", { cls: "row" }, press("Delete it", "delete", "It isn’t checked any more", {}, "primary"), h("button", { cls: "btn", onclick: () => { sure.hidden = true; } }, "Keep it")));
  const part = (title, ...inside) => h("section", {}, h("h2", {}, title), inside);
  openSheet(w.title,
    h("section", {}, h("p", { cls: w.trouble ? "due late" : "due" }, w.now), h("p", { cls: "dim small" }, `It reads ${w.pages.length > 1 ? "these pages" : "one page"} ${w.often}, and tells you when what you asked about changes, not when only the page does. It never installs anything.`)),
    w.candidates?.length > 0 && part(w.pages.length ? "Other pages it found" : "Which page should it check?", h("ul", { cls: "lines" }, w.candidates.map(c => h("li", {}, h("b", {}, c.site), h("span", {}, c.title), c.newest && h("span", { cls: "dim" }, `Newest there: ${c.newest}`), h("span", { cls: "small" }, out(c.url, c.url)), h("div", { cls: "row" }, press("Check this page", "page", "It reads the page now", { url: c.url }, w.pages.length ? "" : "primary")))))),
    w.pages.length > 0 && part("What it reads", h("ul", { cls: "lines" }, w.pages.map(p => h("li", {}, h("span", {}, p.newest || p.site), h("span", { cls: "small" }, out(p.url, p.url)), w.pages.length > 1 && h("div", { cls: "row" }, press("Take it off", "unpage", "It doesn’t read that page any more", { url: p.url })))))),
    w.changes.length > 0 && part("What was new", h("ul", { cls: "lines" }, w.changes.map(c => h("li", {}, h("span", {}, c.what), h("span", { cls: "dim small" }, `${day(c.at)}, ${clock(c.at)}`))))),
    w.note && h("details", {}, h("summary", {}, "Note"), h("p", {}, withLinks(w.note))),
    h("details", { open: w.state === "choose" && !w.candidates?.length }, h("summary", {}, "Use another page"), h("form", { cls: "stack", onsubmit: async e => { e.preventDefault(); if (!address.value.trim()) return address.focus(); try { await api("POST", "watches/" + w.id, { action: "page", url: address.value.trim() }); toast("It reads the page now"); $("sheet").close(); await showHome(); } catch (x) { toast(x.message); } } }, address, h("button", { cls: "btn" }, "Check this page"))),
    h("div", { cls: "row" }, w.state === "choose" && w.candidates && press("Look again", "find", "It is looking for pages"), w.state === "on" && press("Check now", "now", "It is checking"), w.state === "on" && press("Pause", "pause", "Paused"), w.state === "paused" && press("Resume", "resume", "It is checked again", {}, "primary"), h("button", { cls: "btn", onclick: () => { sure.hidden = false; sure.scrollIntoView({ block: "nearest" }); } }, "Delete")), sure);
}
const isClosed = t => t.state === "done" || t.state === "dropped";
async function act(t, action, said, more = {}) {
  try { await api("PUT", "tasks/" + t.id, { action, rev: t.rev, ...more }); if (said) toast(said); return true; }
  catch (e) { toast(e.message); return false; }
  finally { await showHome(); }
}
// Deleting waits a moment, so that it can be undone. The PC hears of it after that, or at once if the app goes out of sight.
let removing = null, swiping = false;
function remove(t) {
  removeNow();
  removing = { t, timer: setTimeout(removeNow, UNDO_MS) };
  homeSeen = ""; drawHome();
  toast("Deleted", () => { if (removing?.t !== t) return; clearTimeout(removing.timer); removing = null; homeSeen = ""; showHome(); });
}
async function removeNow() {
  if (!removing) return;
  const { t, timer } = removing;
  clearTimeout(timer);
  try { await api("PUT", "tasks/" + t.id, { action: "delete", rev: t.rev }, false, true); } catch (e) { toast(e.message); }
  if (removing?.t === t) removing = null;
  homeSeen = ""; await showHome();
}
// A short swipe to the left shows Delete, a long one deletes.
const SHOWN = 92;
function swipes(row, face, t) {
  let from = null, at = 0, open = 0, moved = false;
  const put = x => { at = x; face.style.transform = x ? `translateX(${x}px)` : ""; row.classList.toggle("far", -x > far()); row.classList.toggle("shown", x < 0); };
  const far = () => Math.max(SHOWN + 50, row.clientWidth * .55);
  const end = (gone = false) => { from = null; swiping = false; face.classList.remove("held"); if (gone) return; open = at < -SHOWN / 2 ? -SHOWN : 0; put(open); };
  row.shut = () => { open = 0; put(0); };
  face.onpointerdown = e => { if (!e.isPrimary || e.button) return; moved = false; from = { x: e.clientX, y: e.clientY }; document.querySelectorAll(".swipe.shown").forEach(other => other !== row && other.shut()); };
  face.onpointermove = e => {
    if (!from || !e.isPrimary) return;
    const x = e.clientX - from.x, y = e.clientY - from.y;
    if (!swiping) {
      if (Math.abs(x) < 10 && Math.abs(y) < 10) return;
      if (Math.abs(y) >= Math.abs(x) || x > 0 && !open) { from = null; return; }  // they scroll
      swiping = moved = true; face.setPointerCapture(e.pointerId); face.classList.add("held");
    }
    put(Math.min(0, open + x));
  };
  face.onpointerup = () => { if (!swiping || !from) { from = null; return; } const all = -at > far(); end(all); if (all) { put(-row.clientWidth); setTimeout(() => remove(t), 160); } else showHome(); };
  face.onpointercancel = () => { if (swiping && from) { at = open; end(); showHome(); } from = null; };
  face.addEventListener("click", e => { if (!moved && !open) return; e.stopPropagation(); e.preventDefault(); if (!moved) row.shut(); moved = false; }, true);  // the end of a swipe isn't a tap
}
// An iPhone can leave out the click of the first tap on something that just appeared. So the finger itself counts, and the click
// that may still follow is dropped: it would land on the row that has moved up.
function tapped(button, work) {
  let from = null;
  button.onpointerdown = e => { from = e.isPrimary && !e.button ? { x: e.clientX, y: e.clientY } : null; };
  button.onpointercancel = () => { from = null; };
  button.onpointerup = e => {
    if (!from || Math.hypot(e.clientX - from.x, e.clientY - from.y) > 15) { from = null; return; }
    from = null;
    const drop = c => { c.stopPropagation(); c.preventDefault(); };
    document.addEventListener("click", drop, true); setTimeout(() => document.removeEventListener("click", drop, true), 400);
    work();
  };
  button.onclick = work;  // without a finger or mouse
  return button;
}
function taskRow(t) {
  const closed = isClosed(t), face = h("div", { cls: "face" },
    h("button", { cls: "tick" + (t.state === "done" ? " on" : ""), "aria-label": (closed ? "Put back: " : "Done: ") + t.title, onclick: e => { e.currentTarget.classList.toggle("on"); act(t, closed ? "open" : "done", closed ? "It is back on the list" : "Done").then(ok => ok || (homeSeen = "", showHome())); } }, h("i", {}, icon("check"))),
    h("button", { cls: "open", onclick: () => openTask(t) }, h("b", {}, t.title, t.fresh && h("span", { cls: "new", role: "img", "aria-label": "New" })), (t.question || t.now) && h("span", { cls: "dim" }, t.question || t.now),
      t.state === "later" ? h("span", { cls: "due" }, `Back ${day(t.look_again).toLowerCase()}`) : t.due_words && h("span", { cls: "due" + (t.due < isoDay(new Date()) ? " late" : "") }, cap(t.due_words))));
  const row = h("li", { cls: "swipe" + (closed ? " closed" : "") }, tapped(h("button", { cls: "gone", tabindex: "-1", "aria-hidden": "true" }, "Delete"), () => remove(t)), face);
  swipes(row, face, t);
  return row;
}
function openSheet(title, ...inside) {
  const box = $("sheet");
  sheetTask = null; closeDraft();
  box.replaceChildren(h("header", {}, h("h2", { id: "sheet-title" }, title), h("button", { cls: "icon-btn", "aria-label": "Close", onclick: () => box.close() }, icon("close"))), h("div", { cls: "inside" }, inside));
  if (!box.open) box.showModal();
  box.scrollTop = 0;
}
$("sheet").onclick = e => { if (e.target === $("sheet")) $("sheet").close(); };
$("sheet").onclose = () => { sheetTask = null; closeDraft(); };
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
      : [press("Done", "done", "Done", {}, true), h("button", { cls: "btn", onclick: () => { later.hidden = !later.hidden; } }, "Later"), press("Drop", "dropped", "Dropped")],
      h("button", { cls: "btn", onclick: () => { box.close(); remove(t); } }, "Delete")), later,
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
  if (finished.length) {
    const asked = finished.find(m => m.drafts?.length && was.get(m.id) === "working");
    showHome().then(() => {  // the email that they just asked for opens by itself, unless they are doing something else
      const mail = asked && waitingMails(asked).at(-1);
      if (mail && view === "chat" && visible() && !$("sheet").open && !recording && !$("words").value.trim()) openDraft(mail.id);
    }).catch(() => {});
  }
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
    const like = JSON.stringify([m.text, m.state, m.tasks, waitingMails(m), playing === m.id]), old = drawn.get(m.id);
    if (old?.like === like) { log.append(...old.nodes); continue; }
    const nodes = draw(m);
    if (old) { old.nodes[0].replaceWith(...nodes); old.nodes.slice(1).forEach(n => n.remove()); }
    log.append(...nodes);
    drawn.set(m.id, { like, nodes });
  }
  const working = messages.some(m => m.state === "working" || m.state === "waiting");
  const does = working && !$("words").value.trim() ? "Stop" : "Send";
  if ($("send").getAttribute("aria-label") !== does) { $("send").replaceChildren(icon(does.toLowerCase())); $("send").setAttribute("aria-label", does); }  // not in the middle of a tap
  if (!stay && view === "chat") toEnd();
}
const waitingMails = m => (m.drafts || []).map(n => home?.drafts?.find(d => d.id === n && !d.going)).filter(Boolean);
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
  const mails = waitingMails(m).map(d => h("div", { cls: "card ask mail-card" }, h("b", {}, `Email to ${d.name || d.to[0]}`), h("p", { cls: "dim" }, d.subject), h("button", { cls: "btn primary", onclick: doing(() => openDraft(d.id)) }, "Check and approve")));
  return under.length ? [bubble, ...mails, h("div", { cls: "under " + (m.by === "you" ? "you" : "") }, under)] : [bubble];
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
  hush(); go("chat"); $("words").blur();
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
let barBack = null;
for (const field of [$("words"), $("add-title")]) { field.onfocus = () => { clearTimeout(barBack); document.body.classList.add("typing"); if (field === $("words")) setTimeout(toEnd, 300); }; field.onblur = () => { barBack = setTimeout(() => document.body.classList.remove("typing"), 300); }; }
// A tap on a button next to the field counts at once: the keyboard would close first, and the button would move away from the finger.
for (const b of document.querySelectorAll(".foot form button")) b.addEventListener("mousedown", e => e.preventDefault());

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
let starting = null;
const start = () => starting ??= begin().finally(() => { starting = null; });
async function back() {  // the app was open all the time, and this phone may have been linked again meanwhile, in the browser
  if (!me?.linked) return start();
  listen(); showHome(); nowSeen();
  const now = await api("GET", "me").catch(() => null), before = me.push;
  if (!now) return;
  if (!now.linked) return start();
  me = now;
  await checkAlerts().catch(() => {});
  showSetup();
  if (me.push !== before && $("setup").children.length) go("home");
}
async function begin() {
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
  go("chat"); listen(); showHome();
  await checkAlerts().catch(() => {});
  showSetup();
  if (hash) follow(hash);
  else if ($("setup").children.length) go("home");  // alerts or the Home Screen still need something from them
}
document.addEventListener("visibilitychange", () => {
  if (!visible()) removeNow();
  if (visible()) back();
  else { polling?.abort(); polling = null; if (recording) finishRecording(false); }
});
$("sheet").addEventListener("close", nowSeen);
setInterval(() => { if (visible() && me?.linked) showHome(); }, 30000);
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.addEventListener("message", e => typeof e.data?.go === "string" && follow(e.data.go));
}
start();
