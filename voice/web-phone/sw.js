// Runs on the phone also when the app is closed: shows an alert, and opens the right place when it is tapped. It keeps no copy of anything.
const OFFLINE = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Assistant</title><body><h1>The assistant can’t be reached</h1><p>Check that Tailscale is on, that the PC is awake, and that the assistant is running there.</p><p><a href="/">Try again</a></p>
<style>body{font:17px/1.5 system-ui,sans-serif;margin:0;padding:24vh 24px;text-align:center;color-scheme:light dark;background:light-dark(#f3f6f5,#0f1413);color:light-dark(#14201c,#e6edea)}
h1{font-size:22px}a{display:inline-block;padding:12px 28px;border-radius:12px;background:light-dark(#0b7a66,#45c9ad);color:light-dark(#fff,#06231d);font-weight:600;text-decoration:none}</style></body></html>`;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", e => {  // not /allowed: Google sends them there, and it leads on to the app, which only the browser itself can follow
  if (e.request.mode === "navigate" && new URL(e.request.url).pathname !== "/allowed") e.respondWith((async () => {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 8000);
    const offline = () => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } });
    try { const got = await fetch(e.request.url, { signal: stop.signal, credentials: "same-origin" }); return got.ok ? got : offline(); }  // not ok: the PC is there, and the assistant isn't yet
    catch { return offline(); }
    finally { clearTimeout(timer); }
  })());
});

self.addEventListener("push", e => {
  let said = {};
  try { said = e.data.json(); } catch { /* still show something: an iPhone stops alerts that show nothing */ }
  e.waitUntil(self.registration.showNotification(said.title || "Assistant", { body: said.body || "Something needs you.", tag: said.tag || "news", renotify: true, icon: "/icon-192.png", data: { url: said.url || "/" } }));
});

self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || "/", self.location.origin);
  e.waitUntil((async () => {
    if (url.origin !== self.location.origin) return;
    const [open] = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (!open) return self.clients.openWindow(url.href);
    open.postMessage({ go: url.hash });
    return open.focus();
  })());
});
