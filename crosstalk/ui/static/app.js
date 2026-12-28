// SPDX-License-Identifier: GPL-3.0-or-later
// The air board page. Polls this server (never the station directly) every 3 s while the tab is visible,
// as Subwave's Dash does. No framework, no build step.
"use strict";

const $ = (name) => document.querySelector(`[data-bind="${name}"]`);
let csrf = null;
let failures = 0;
let timer = null;
let inFlight = false;

function text(name, value) {
  const el = $(name);
  if (el) el.textContent = value;
}

function toast(msg, kind = "ok", ms = 4000) {
  const box = document.querySelector(".toasts");
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.textContent = msg;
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

function setOnAir(online, known) {
  const bulb = $("bulb");
  const state = $("state");
  bulb.className = online ? "hs-bulb hs-on" : "hs-bulb";
  state.className = online ? "hs-state" : "hs-state hs-off";
  state.textContent = online ? "Live" : known ? "Off Air" : "…";
  const bead = $("bead");
  bead.className = online ? "bead on" : "bead";
  const label = online ? "on air" : known ? "off air" : "on-air state unknown";
  bead.setAttribute("aria-label", label);
  bead.title = label;
  $("livePill").hidden = !online;
}

function unreachable() {
  failures += 1;
  if (failures < 4) return;
  setOnAir(false, false);  // unknown, not "Off Air": we can't see the station
  text("showOnAir", "offline");
  text("showCell", "—");
  text("listeners", "—");
  const np = $("np");  // never leave a stale track on screen
  np.replaceChildren();
  const d = document.createElement("div");
  d.className = "none";
  d.textContent = "Can't reach the controller";
  np.appendChild(d);
}

function renderStation(s) {
  if (!s.reachable) {
    unreachable();
    return;
  }
  failures = 0;
  const online = s.streamOnline && s.health && s.health.status === "on-air";
  setOnAir(online, true);

  const np = $("np");
  np.replaceChildren();
  const t = s.nowPlaying || {};
  if (t.title) {
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = `${t.title} `;
    const artist = document.createElement("span");
    artist.className = "artist";
    artist.textContent = t.artist ? `— ${t.artist}` : "";
    title.appendChild(artist);
    const cap = document.createElement("div");
    cap.className = "caption";
    cap.style.marginTop = "6px";
    const show = s.show || {};
    cap.textContent = [show.host ? `DJ ${show.host}` : "", show.name || ""].filter(Boolean).join(" · ");
    np.append(title, cap);
  } else {
    const d = document.createElement("div");
    d.className = "none";
    d.textContent = "nothing reported playing";
    np.appendChild(d);
  }

  const show = s.show || {};
  const ours = s.configuredShow && show.id === s.configuredShow;
  text("showOnAir", show.name ? (ours ? `${show.name} · on air now` : show.name) : "no show");
  text("showCell", show.name || "—");
  text("listeners", s.listeners == null ? "—" : String(s.listeners));

  if (s.stationAt) {
    const at = new Date(s.stationAt);
    text("clock", at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
    const skew = (s.localMs - at.getTime()) / 1000;
    const shown = Math.abs(skew) < 0.05 ? 0 : skew;
    text("skew", (shown > 0 ? "+" : "") + shown.toFixed(1));
    $("skewRead").classList.toggle("warn", Math.abs(skew) > 5);
  }
}

async function poll() {
  if (inFlight) return;  // one read at a time: a slow station must not stack them up or answer out of order
  inFlight = true;
  try {
    renderStation(await api("/api/ui/station"));
  } catch (e) {
    unreachable();
    if (failures === 4) toast(`Something went wrong talking to this page's server. ${e.message}`, "err", 6000);
  } finally {
    inFlight = false;
  }
}

function schedule() {
  clearInterval(timer);
  timer = null;
  if (document.visibilityState === "visible") {
    poll();
    timer = setInterval(poll, 3000);
  }
}

async function start() {
  const s = await api("/api/ui/session");
  csrf = s.csrf;
  text("version", s.version);
  if (s.station) text("station", s.station);
  if (s.show) text("showName", s.show);
  document.title = `${s.show || "Crosstalk"} · admin`;
  $("plainLan").hidden = !s.plainLan;
  if (s.stationAdmin) {
    const a = $("stationAdmin");
    a.href = s.stationAdmin;
    a.hidden = false;
  }
  const out = document.querySelector('[data-action="signout"]');
  out.addEventListener("click", async () => {
    await api("/api/ui/signout", { method: "POST", body: "{}" }).catch(() => {});
    location.reload();
  });
  document.addEventListener("visibilitychange", schedule);
  schedule();
}

start().catch((e) => toast(`Can't start the page: ${e.message}`, "err", 8000));
