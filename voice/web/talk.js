// The Talk page: the microphone, the replies and the connection to the voice server.
const $ = id => document.getElementById(id);
const LABELS = {
  connecting: ["Connecting", "One moment."],
  off: ["Voice is off", "Press Start and allow the microphone."],
  listening: ["Listening", "Just talk."], hearing: ["Hearing you", "Pause when you're done."],
  thinking: ["Thinking", ""], speaking: ["Speaking", "Talk over it to interrupt."],
  muted: ["Muted", "It can't hear you."], lost: ["Disconnected", "Is the voice server running? Trying again..."],
  replaced: ["Open in another tab", "Reload this page to use it here."],
};
let tries = 0, waiting = "", everConnected = false;  // a message typed before the connection was there
let ws, serverState = "listening", muted = false, connected = false, replaced = false;
let mic = null, micCtx = null, outCtx = null, outRate = 24000;
let level = 0, turnNow = 0, playAt = 0, sources = new Set(), ended = 0;
let partial = null, bubble = null, bubbleTurn = 0;
let aside = null;  // set while the microphone is for the chat in the corner (helper.js)

// ---- display ----
function show() {
  let s = replaced ? "replaced" : !connected ? (everConnected || tries > 2 ? "lost" : "connecting") : serverState;
  if (connected && !replaced && s === "listening") s = !mic ? "off" : muted ? "muted" : s;
  document.body.dataset.state = s;
  aside?.state(s);
  let [title, hint] = LABELS[s];
  if (s === "listening" && $("ptt").checked) hint = "Hold the button or Space to talk.";
  if (s === "hearing" && $("ptt").checked) hint = "Let go when you're done.";
  $("status").textContent = $("voice-now").textContent = title; $("hint").textContent = hint;
  $("stop").hidden = !["thinking", "speaking"].includes(s);
  $("start").hidden = !!mic; $("mute").hidden = !mic; $("talk").hidden = !mic || !$("ptt").checked;
  $("start").disabled = !connected || replaced;
}
const toEnd = () => { $("log").scrollTop = $("log").scrollHeight; };
function add(cls, text) {
  $("empty")?.remove();
  const el = document.createElement("div");
  el.className = cls; el.textContent = text;
  $("log").append(el); toEnd();
  return el;
}
setInterval(() => { level *= .85; $("dot").style.setProperty("--level", Math.min(1, level * 6).toFixed(2)); }, 60);

// ---- connection ----
const send = m => ws?.readyState === 1 && ws.send(JSON.stringify(m));
const sendSettings = () => send({ type: "settings", pause: $("pause").value, push_to_talk: $("ptt").checked && !aside, helping: !!aside });
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => { connected = everConnected = true; sendSettings(); show(); if (waiting) { say(waiting); waiting = ""; } };
  ws.onclose = () => { connected = false; tries++; silence(); show(); if (!replaced) setTimeout(connect, 2000); };
  ws.onmessage = e => typeof e.data === "string" ? handle(JSON.parse(e.data)) : play(e.data);
}
function handle(m) {
  if (aside && ["heard", "partial", "interrupt"].includes(m.type)) { if (m.type === "interrupt") silence(m.turn); return aside[m.type](m); }
  if (m.type === "hello") outRate = m.rate;
  else if (m.type === "state") { serverState = m.state; show(); }
  else if (m.type === "partial") {
    if (!m.text) { partial?.remove(); partial = null; return; }
    partial ??= add("msg you partial", "");
    partial.textContent = m.text; toEnd();
  } else if (m.type === "you") {
    partial ??= add("msg you", "");
    partial.className = "msg you"; partial.textContent = m.text; partial = bubble = null;
  } else if (m.type === "reply") {
    if (!bubble || bubbleTurn !== m.turn) { bubble = add("msg agent", ""); bubbleTurn = m.turn; }
    bubble.textContent += m.text; toEnd();
  } else if (m.type === "tool") { add("note", "Used " + m.name.replaceAll("_", " ")); bubble = null; }
  else if (m.type === "timing") $("hint").textContent = `Replied in ${(m.ms / 1000).toFixed(1)}s. Talk over it to interrupt.`;
  else if (m.type === "reply_end") { ended = m.turn; checkPlayed(); }
  else if (m.type === "interrupt") { silence(m.turn); partial = bubble = null; }
  else if (m.type === "error") add("msg error", m.text);
  else if (m.type === "replaced") { replaced = true; aside?.lost(); stopMic(); show(); }
}

// ---- playback ----
function speaker() { outCtx ??= new AudioContext(); if (outCtx.state === "suspended") outCtx.resume(); return outCtx; }
function play(data) {
  const turn = new DataView(data).getUint32(0, true);
  if (turn < turnNow) return;  // late audio from a reply that was interrupted
  turnNow = turn;
  const pcm = new Int16Array(data.slice(4)), ctx = speaker(), buf = ctx.createBuffer(1, pcm.length, outRate);
  const ch = buf.getChannelData(0); let peak = 0;
  for (let i = 0; i < pcm.length; i++) { ch[i] = pcm[i] / 32768; peak = Math.max(peak, Math.abs(ch[i])); }
  const src = ctx.createBufferSource(); src.buffer = buf; src.connect(ctx.destination);
  playAt = Math.max(playAt, ctx.currentTime + .06);
  src.start(playAt); playAt += buf.duration; sources.add(src);
  setTimeout(() => level = Math.max(level, peak / 5), Math.max(0, (playAt - buf.duration - ctx.currentTime) * 1000));
  src.onended = () => { sources.delete(src); checkPlayed(); };
}
function checkPlayed() { if (ended && !sources.size) { send({ type: "played", turn: ended }); ended = 0; } }
function silence(turn = 0) {  // turn: the one that was interrupted. Sound of it that is still on its way isn't played
  for (const s of sources) { s.onended = null; try { s.stop(); } catch {} }
  sources.clear(); playAt = 0; ended = 0; turnNow = Math.max(turnNow, turn + 1);
}

// ---- microphone ----
async function startMic() {
  $("start").disabled = true;
  try {
    speaker();
    const stream = await navigator.mediaDevices.getUserMedia(
      { audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    micCtx = new AudioContext({ sampleRate: 16000 });
    await micCtx.audioWorklet.addModule("mic.js");
    const node = new AudioWorkletNode(micCtx, "mic", { numberOfOutputs: 0 });
    micCtx.createMediaStreamSource(stream).connect(node);
    node.port.onmessage = ({ data }) => {
      if (muted || ws?.readyState !== 1) return;
      ws.send(data.buffer);
      if (serverState !== "speaking") { let p = 0; for (const v of data) p = Math.max(p, Math.abs(v)); level = Math.max(level, p / 32768 / 2); }
    };
    stream.getTracks()[0].onended = () => { stopMic(); (aside?.error ?? (text => add("msg error", text)))("The microphone was disconnected. Press the button to try again."); show(); };
    mic = stream;
  } catch (e) {
    stopMic();
    (aside?.error ?? (text => add("msg error", text)))(e.name === "NotAllowedError" ? "The microphone is blocked. Allow it using the icon beside the address, then press Start again."
      : e.name === "NotFoundError" ? "No microphone was found. Plug one in, then press Start again."
      : "The microphone couldn't start: " + e.message);
  }
  show();
}
function stopMic() { mic?.getTracks().forEach(t => t.stop()); micCtx?.close(); mic = micCtx = null; }

// ---- controls ----
$("start").onclick = startMic;
$("mute").onclick = () => {
  muted = !muted;
  mic.getTracks().forEach(t => t.enabled = !muted);
  $("mute").textContent = muted ? "Unmute" : "Mute"; $("mute").setAttribute("aria-pressed", muted);
  if (muted) { talk(false); send({ type: "mute" }); if (serverState === "hearing") serverState = "listening"; partial?.remove(); partial = null; }
  show();
};
$("stop").onclick = () => send({ type: "stop" });
$("pause").onchange = sendSettings;
$("ptt").onchange = () => { talk(false); sendSettings(); if (serverState === "hearing") serverState = "listening"; show(); };
$("form").onsubmit = e => {
  e.preventDefault();
  say($("text").value.trim());
};
function say(text) {
  if (!text || replaced) return;
  $("text").value = "";
  if (connected) { speaker(); send({ type: "text", text }); } else waiting = text;
}
for (const b of document.querySelectorAll(".tries button")) b.onclick = () => say(b.textContent);
let down = false;
function talk(on) {
  if (on === down || (on && (aside || !mic || muted || !$("ptt").checked))) return;
  down = on; $("talk").classList.toggle("down", on); send({ type: "talk", down: on });
}
$("talk").onpointerdown = e => { $("talk").setPointerCapture(e.pointerId); talk(true); };
$("talk").onpointerup = $("talk").onpointercancel = () => talk(false);
const spaceTalks = e => e.code === "Space" && document.body.dataset.view === "talk" && $("ptt").checked && mic && !["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName) && !e.target.closest?.("#helper");
addEventListener("keydown", e => { if (spaceTalks(e)) { e.preventDefault(); talk(true); } });
addEventListener("keyup", e => { if (e.code === "Space" && down) { e.preventDefault(); talk(false); } });
addEventListener("blur", () => talk(false));

show(); connect();
