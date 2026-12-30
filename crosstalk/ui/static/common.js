// SPDX-License-Identifier: GPL-3.0-or-later
// Shared by the kit's pages: element helpers, toasts, and calls to this server (never to the station directly).
// Everything shown is set with textContent.
"use strict";

const $ = (name) => document.querySelector(`[data-bind="${name}"]`);
const act = (name) => document.querySelector(`[data-action="${name}"]`);
let csrf = null;

function text(name, value) {
  const el = $(name);
  if (el) el.textContent = value;
}

function el(tag, cls, content) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (content != null) e.textContent = content;
  return e;
}

function badge(label, kind, dot) {
  const b = el("span", `badge ${kind || ""}`.trim());
  if (dot) b.appendChild(el("span", "dot"));
  b.appendChild(document.createTextNode(label));
  return b;
}

function toast(msg, kind = "ok", ms = 4000) {
  const box = document.querySelector(".toasts");
  const t = el("div", `toast ${kind}`, msg);
  box.appendChild(t);
  setTimeout(() => t.remove(), ms);
}

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (opts.method === "POST") {
    headers["Content-Type"] = "application/json";
    if (csrf) headers["X-Crosstalk-Csrf"] = csrf;
  }
  const ctl = new AbortController();
  const stop = setTimeout(() => ctl.abort(), 20000);  // a read that never answers must not freeze the page
  try {
    const r = await fetch(path, Object.assign({}, opts, { headers, credentials: "same-origin", cache: "no-store",
                                                          signal: ctl.signal }));
    if (r.status === 401) {
      location.assign("/");  // the server shows the sign-in page there
      throw new Error("signed out");
    }
    const body = await r.json().catch(() => ({}));  // inside the timeout: a stalled body must not freeze us
    if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
    return body;
  } finally {
    clearTimeout(stop);
  }
}

// Times in the station's zone, when a page knows it.
let stationZone;

function clockOf(ms) {
  if (ms == null) return "—";
  try {
    return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit",
                                                 hour12: false, timeZone: stationZone });
  } catch (e) {
    return new Date(ms).toLocaleTimeString([], { hour12: false });
  }
}

function longDate(name) {
  return new Date(`${name}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric",
                                                                    month: "long", timeZone: "UTC" });
}

function shortDate(name) {
  return new Date(`${name}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric",
                                                                    month: "short", timeZone: "UTC" });
}

// The rail and the session: the station's name, the version, the station admin link, sign out.
async function startShell() {
  const s = await api("/api/ui/session");
  csrf = s.csrf;
  text("version", s.version);
  if (s.station) text("station", s.station);
  $("plainLan").hidden = !s.plainLan;
  paintSetupCount(s.setup);
  if (s.stationAdmin) {
    const a = $("stationAdmin");
    a.href = s.stationAdmin;
    a.hidden = false;
  }
  act("signout").addEventListener("click", async () => {
    await api("/api/ui/signout", { method: "POST", body: "{}" }).catch(() => {});
    location.reload();
  });
  return s;
}

// Setup's count in the rail: how many of its steps are ready.
function paintSetupCount(setup) {
  const pill = $("setupCount");
  if (!pill || !setup) return;
  pill.hidden = false;
  pill.textContent = `${setup.ready} / ${setup.of}`;
  pill.title = setup.ready === setup.of ? "every setup step is ready" : `${setup.of - setup.ready} setup step(s) to do`;
}

// The top bar on pages other than Today: the station, read when asked (the pages read it every 5 s).

async function readStation() {
  try {
    const s = await api("/api/ui/station");
    const online = s.reachable && s.streamOnline && s.health && s.health.status === "on-air";
    const bead = $("bead");
    bead.className = online ? "bead on" : "bead";
    const label = online ? "on air" : s.reachable ? "off air" : "on-air state unknown";
    bead.setAttribute("aria-label", label);
    bead.title = label;
    $("livePill").hidden = !online;
    const sh = s.show || {};
    const ours = s.configuredShow && sh.id === s.configuredShow;
    text("showOnAir", !s.reachable ? "offline" : sh.name ? (ours ? `${sh.name} · on air now` : sh.name) : "no show");
    if (s.stationAt) text("clock", clockOf(Date.parse(s.stationAt)).slice(0, 5));
  } catch (e) {
    text("showOnAir", "offline");
  }
}
