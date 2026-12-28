// SPDX-License-Identifier: GPL-3.0-or-later
"use strict";

const $ = (name) => document.querySelector(`[data-bind="${name}"]`);

const ctl = new AbortController();
setTimeout(() => ctl.abort(), 10000);
fetch("/api/ui/session", { credentials: "same-origin", cache: "no-store", signal: ctl.signal })
  .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
  .then((s) => {
    if (s.station) $("station").textContent = s.station;
    $("plainLan").hidden = !s.plainLan;
  })
  .catch(() => { $("plainLan").hidden = false; })  // can't tell: assume the network can read it
  // Enabled only now: the form works through this script (never a plain GET or POST), and any plain-http
  // warning is on screen before a password can be sent.
  .finally(() => { $("submit").disabled = false; });

document.querySelector('[data-action="reveal"]').addEventListener("click", (e) => {
  const pw = document.getElementById("pw");
  const shown = pw.type === "text";
  pw.type = shown ? "password" : "text";
  e.currentTarget.firstChild.textContent = shown ? "Show" : "Hide";
});

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("submit");
  const err = $("error");
  err.hidden = true;
  btn.disabled = true;
  btn.textContent = "Signing in…";
  try {
    const r = await fetch("/api/ui/signin", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: document.getElementById("pw").value }),
    });
    const body = await r.json().catch(() => ({}));
    if (r.ok) {
      location.assign("/");
      return;
    }
    err.textContent = body.error || "Something went wrong. Try again.";
    err.hidden = false;
  } catch {
    err.textContent = "Can't reach this page's server.";
    err.hidden = false;
  }
  btn.disabled = false;
  btn.textContent = "Sign in";
});
