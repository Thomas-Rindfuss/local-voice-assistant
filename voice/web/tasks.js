// The task list. The building blocks (h, icon, api, toast, confirmBox and so on) are in app.js.

let taskList = null, taskAsked = 0, taskSeen = "";
const TASK_GROUPS = [["open", "To do"], ["waiting", "Waiting for someone else"], ["later", "Later"], ["closed", "Finished lately"]];
const TASK_BY = { voice: "by voice", page: "on this page", clock: "by itself" };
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
  const all = found.tasks.filter(t => words.every(w => `${t.title} ${t.now}`.toLowerCase().includes(w)));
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
  box.replaceChildren(...parts);
}
async function taskAct(t, action, said, more = {}) {
  try { await api("PUT", "tasks/" + t.id, { who: taskList.who, rev: t.rev, action, ...more }); if (said) toast(said); } catch (e) { toast(e.message, true); }
  await showTasks();
}
function taskRow(t) {
  const closed = ["done", "dropped"].includes(t.state), today = isoDay(new Date());
  const late = !closed && t.due && t.due < today, soon = !closed && t.due === today;
  return h("li", { cls: closed ? "closed" : "" },
    h("button", { type: "button", cls: "tick" + (t.state === "done" ? " on" : ""), "data-key": t.id + " tick", "aria-label": closed ? `Put back: ${t.title}` : `Done: ${t.title}`, title: closed ? "Put back" : "Done",
      onclick: () => taskAct(t, closed ? "open" : "done", closed ? "It is back on the list" : "Done") }, icon("check")),
    h("button", { type: "button", cls: "row-main", "data-key": t.id + " open", "aria-label": `Open: ${t.title}`, onclick: () => taskEdit(t) }, h("b", {}, t.title), t.now && h("span", { cls: "dim" }, t.now)),
    h("span", { cls: "when" }, t.state === "later" ? h("span", { cls: "tag" }, icon("clock"), `Back ${taskDay(t.look_again).replace(/^(To|Yes)/, c => c.toLowerCase())}`)
      : t.state === "dropped" ? h("span", { cls: "tag" }, "Dropped") : t.due && !closed && h("span", { cls: "tag" + (late ? " bad" : soon ? " on" : "") }, late ? "Was due " + taskDay(t.due).replace(/^Y/, "y") : taskDay(t.due))));
}

function taskEdit(t) {
  const box = $("editor"), id = { title: newId(), note: newId(), due: newId(), until: newId() };
  const title = h("input", { type: "text", id: id.title, maxlength: 80, value: t.title, autocomplete: "off" });
  const note = h("textarea", { id: id.note, rows: 3, maxlength: 400, value: t.now });
  const due = h("input", { type: "date", id: id.due, value: t.due || "" });
  const until = h("input", { type: "date", id: id.until, min: dayAhead(1), value: t.look_again || dayAhead(7) });
  const states = [["open", "To do"], ["waiting", "Waiting"], ["later", "Later"], ["done", "Done"], ["dropped", "Dropped"]].map(([v, label]) =>
    [h("input", { type: "radio", name: "task-state", value: v, checked: v === t.state, onchange: () => { untilRow.hidden = chosen() !== "later"; } }), label]);
  const chosen = () => states.find(([i]) => i.checked)[0].value;
  const untilRow = h("div", { cls: "field", hidden: t.state !== "later" }, h("label", { for: id.until }, "Hide it until"), h("div", {}, until), h("p", {}, "It comes back on the list that day. It doesn’t ring: for that, ask for a reminder."));
  const problem = h("div", { cls: "notice bad", role: "alert", hidden: true });
  const show = (head, text, ...more) => { problem.replaceChildren(h("b", {}, head), h("span", {}, text), ...more); problem.hidden = false; problem.scrollIntoView({ block: "nearest" }); };
  const read = () => ({ title: title.value.trim(), note: note.value.trim(), due: due.value || null, state: chosen(), ...(chosen() === "later" ? { until: until.value } : {}) });
  let start = JSON.stringify(read()), rev = t.rev;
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
          h("button", { type: "button", cls: "btn compact", onclick: () => { rev = now.rev; send(action, action === "edit" ? read() : more, said); } }, "Keep mine")));
    }
  };
  const save = h("button", { type: "button", cls: "btn primary", onclick: () => {
    if (!title.value.trim()) { show("Not saved yet", "Give it a title."); return title.focus(); }
    if (due.validity.badInput) return show("Not saved yet", "The date isn’t complete.");
    send("edit", read(), "Saved");
  } }, "Save");
  const close = async () => { if (start === null || JSON.stringify(read()) === start || await confirmBox("Leave without saving?", "What you changed here will be lost.", "Leave")) { start = null; box.close(); } };
  const stamp = s => { const d = new Date(s); return `${dayOf(d)}, ${timeOf(d)}`; };
  box.replaceChildren(
    h("header", {}, h("h2", { id: "editor-title" }, "Task"), iconButton("close", "Close", close)),
    h("div", { cls: "fields" }, problem,
      h("div", { cls: "field" }, h("label", { for: id.title }, "What"), title),
      h("div", { cls: "field" }, h("label", { for: id.note }, "Note"), note),
      h("div", { cls: "field" }, h("label", { for: id.due }, "Due"), h("div", {}, due)),
      h("fieldset", { cls: "field" }, h("legend", {}, "How it stands"), h("div", { cls: "segments" }, states.map(([i, label]) => h("label", {}, i, h("span", {}, label))))), untilRow,
      h("div", { cls: "field" }, h("b", {}, "What happened"), h("ol", { cls: "happened" }, [...t.history].reverse().map(e => h("li", {}, h("span", {}, e.what.replace(/\d{4}-\d\d-\d\d/g, taskDay)), h("span", { cls: "dim small" }, `${stamp(e.at)}, ${TASK_BY[e.by] || e.by}`)))))),
    h("footer", {}, h("button", { type: "button", cls: "btn danger", onclick: async () => {
      if (await confirmBox("Delete this task?", "It is gone for good, with its history. To keep that, choose Dropped instead.", "Delete")) send("delete", {}, "Deleted");
    } }, "Delete"), h("button", { type: "button", cls: "btn push", onclick: close }, "Cancel"), save));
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
