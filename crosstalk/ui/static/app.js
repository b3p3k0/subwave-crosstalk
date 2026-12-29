// SPDX-License-Identifier: GPL-3.0-or-later
// The Today page. Polls this server (never the station directly) every 3 s while the tab is visible,
// as Subwave's Dash does. No framework, no build step. Everything shown is set with textContent.
"use strict";

const $ = (name) => document.querySelector(`[data-bind="${name}"]`);
const act = (name) => document.querySelector(`[data-action="${name}"]`);
let csrf = null;
let failures = 0;
let timer = null;
let inFlight = false;
let showName = "Crosstalk";
let station = null;      // the last station read, for the runner card
let today = null;        // the last episode read
let busy = false;        // a dialog's request is on its way

const STATE = {
  "not uploaded": ["Not uploaded", ""],
  uploaded: ["Uploaded", "ink"],
  pressed: ["Pressed", "accent"],
  "on air": ["On air", "accent"],
  finished: ["Played", "solid"],
  missed: ["Missed", "danger"],
  stopped: ["Stopped", "danger"],
};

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

// ---- times, in the station's zone (the part times in the config are the station's)

function zone() {
  return (today && today.timezone) || undefined;
}

function clockOf(ms) {
  if (ms == null) return "—";
  try {
    return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit",
                                                 hour12: false, timeZone: zone() });
  } catch (e) {
    return new Date(ms).toLocaleTimeString([], { hour12: false });
  }
}

function dayOf(ms) {
  try {
    return new Date(ms).toLocaleDateString("en-CA", { timeZone: zone() });
  } catch (e) {
    return new Date(ms).toLocaleDateString("en-CA");
  }
}

function whenOf(iso) {
  const t = Date.parse(iso || "");
  if (Number.isNaN(t)) return "";
  const hm = clockOf(t);
  const day = dayOf(t);
  return today && day === today.today ? hm : `${day.slice(5)} ${hm.slice(0, 5)}`;
}

function length(sec) {
  if (sec == null) return "—";
  const s = Math.round(sec);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function longDate(name) {
  return new Date(`${name}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric",
                                                                    month: "long", timeZone: "UTC" });
}

// ---- the station strip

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
  station = null;
  setOnAir(false, false);  // unknown, not "Off Air": we can't see the station
  text("showOnAir", "offline");
  text("showCell", "—");
  text("listeners", "—");
  $("np").replaceChildren(el("div", "none", "Can't reach the controller"));  // never leave a stale track up
  renderRunner();
}

function renderStation(s) {
  if (!s.reachable) {
    unreachable();
    return;
  }
  failures = 0;
  station = s;
  const online = s.streamOnline && s.health && s.health.status === "on-air";
  setOnAir(online, true);

  const np = $("np");
  np.replaceChildren();
  const t = s.nowPlaying || {};
  const sh = s.show || {};
  if (t.title) {
    const title = el("div", "title", `${t.title} `);
    title.appendChild(el("span", "artist", t.artist ? `— ${t.artist}` : ""));
    const cap = el("div", "caption", [sh.host ? `DJ ${sh.host}` : "", sh.name || ""].filter(Boolean).join(" · "));
    cap.style.marginTop = "6px";
    np.append(title, cap);
  } else {
    np.appendChild(el("div", "none", "nothing reported playing"));
  }

  const ours = s.configuredShow && sh.id === s.configuredShow;
  text("showOnAir", sh.name ? (ours ? `${sh.name} · on air now` : sh.name) : "no show");
  text("showCell", sh.name || "—");
  text("listeners", s.listeners == null ? "—" : String(s.listeners));

  if (s.stationAt) {
    const at = new Date(s.stationAt);
    text("clock", at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
    const skew = (s.localMs - at.getTime()) / 1000;
    const shown = Math.abs(skew) < 0.05 ? 0 : skew;
    text("skew", (shown > 0 ? "+" : "") + shown.toFixed(1));
    $("skewRead").classList.toggle("warn", Math.abs(skew) > 5);
  }
  renderRunner();
}

// ---- the episode

function show(name, on) {
  $(name).hidden = !on;
}

function renderToday(d) {
  today = d;
  const err = $("todayError");
  err.hidden = !d.error;
  err.textContent = d.error || "";
  act("note").disabled = act("stop").disabled = !d.episode;

  if (!d.episode) {
    text("epTitle", showName);
    text("epLede", "No episode is coming up.");
    text("nothingWhy", d.error ? "Fix the config, and this page picks it up by itself."
      : `No episode folder for today (${d.today || "?"}) or later in ${d.folder || "the episodes folder"}. `
        + "Make one with: python3 -m crosstalk new YYYY-MM-DD");
    show("nothing", true);
    ["pipelineCard", "boardRow", "activityCard"].forEach((n) => show(n, false));
    return;
  }
  show("nothing", false);
  text("epTitle", `${showName}, ${longDate(d.episode)}`);
  text("epLede", d.isToday
    ? "Today's episode, from plan to air. Send the producer a note at any time, and stop the show if you need to."
    : `The next episode to air. There is none today (${d.today}).`);
  const have = Array.isArray(d.parts);
  ["pipelineCard", "boardRow", "activityCard"].forEach((n) => show(n, have));
  if (!have) return;
  renderSteps(d.pipeline || []);
  renderParts(d.parts);
  renderRunner();
  renderFeed(d.activity || [], d.notes || []);
}

function renderSteps(steps) {
  const box = $("steps");
  box.replaceChildren();
  steps.forEach((s, i) => {
    const partway = !s.done && s.count > 0;
    const cell = el("div", `step${s.done ? " done" : ""}${partway ? " part" : ""}`);
    const top = el("div", "top");
    top.append(el("span", "mark", s.done ? "✓" : partway ? "…" : ""), el("span", "n", String(i + 1).padStart(2, "0")));
    const count = s.of ? `${s.count} of ${s.of} parts` : s.done ? "done" : "not yet";
    cell.append(top, el("div", "name", s.label), el("div", "count", count));
    box.appendChild(cell);
  });
}

function renderParts(rows) {
  const body = $("parts");
  body.replaceChildren();
  for (const r of rows) {
    const tr = el("tr", r.state === "on air" ? "live" : "");
    const [label, kind] = STATE[r.state] || [r.state, ""];
    [String(r.part), length(r.seconds), r.planned || "—", r.latest || "—",
     r.pressedAt ? clockOf(r.pressedAt * 1000) : "—", r.heardAt ? clockOf(r.heardAt) : "—"]
      .forEach((c) => tr.appendChild(el("td", "num", c)));
    const st = el("td");
    st.appendChild(badge(label, kind, r.state === "on air" || r.state === "pressed"));
    tr.appendChild(st);
    body.appendChild(tr);
  }
}

function renderRunner() {
  if (!today || !today.runner) return;
  const r = today.runner;
  const state = $("runState");
  state.replaceChildren(r.running ? badge("Running", "accent", true) : badge("Not running"));
  if (r.running && r.since) state.appendChild(el("span", "note-text", ` since ${clockOf(r.since * 1000)}`));
  $("runStop").replaceChildren(r.stop ? badge("Present: nothing more will be pressed", "danger")
    : document.createTextNode("none"));
  if (!station) {
    text("runShow", "can't see the station");
    text("runOverride", "—");
    return;
  }
  const sh = station.show || {};
  const ours = station.configuredShow && sh.id === station.configuredShow;
  $("runShow").replaceChildren(ours ? document.createTextNode(`yes: ${sh.name || sh.id}`)
    : badge(`not ours: ${sh.name || sh.id || "none"}`, today.isToday ? "danger" : ""));
  text("runOverride", station.override == null ? "can't tell" : station.override ? "on: a run would stop" : "none");
}

function eventText(e) {
  switch (e.step) {
    case "run start": return `Run started: ${e.parts} parts for ${e.air_date}.`;
    case "pressed": return `Pressed part ${e.part}. It plays at the next track boundary.`;
    case "already queued": return `Part ${e.part} was already queued.`;
    case "ON AIR": return `Heard part ${e.part} on air.`;
    case "finished": return `Part ${e.part} finished.`;
    case "STOPPED": return `Stopped: ${e.reason || "no reason given"}.`;
    case "WARNING": return e.note || "Warning.";
    case "run done": return "Run done.";
    default:
      if ((e.step || "").startsWith("press uncertain")) return `Part ${e.part}: press uncertain. Watching, not pressing again.`;
      return [e.step, e.reason, e.error].filter(Boolean).join(": ");
  }
}

function renderFeed(events, notes) {
  const items = events.map((e) => ({ t: Date.parse(e.t || "") || 0, when: whenOf(e.t), who: "Runner",
                                     kind: e.step === "STOPPED" || e.step === "WARNING" ? "danger" : "",
                                     what: eventText(e) }))
    .concat(notes.map((n) => ({ t: Date.parse((n.at || "").replace(" ", "T")) || 0,
                                when: n.at ? n.at.slice(5) : "", who: "Note", kind: "accent", what: n.text })))
    .sort((a, b) => b.t - a.t);
  const box = $("feed");
  box.replaceChildren();
  if (!items.length) {
    const e = el("div", "empty");
    e.append(el("div", "t", "Nothing here yet"), el("div", "d", "The runner's log and your notes show up here."));
    box.appendChild(e);
    return;
  }
  for (const it of items.slice(0, 40)) {
    const row = el("div", "e");
    const who = el("span");
    who.appendChild(badge(it.who, it.kind));
    row.append(el("span", "when", it.when), who, el("span", "what", it.what));
    box.appendChild(row);
  }
}

// ---- polling

async function poll() {
  if (inFlight) return;  // one read at a time: a slow station must not stack them up or answer out of order
  inFlight = true;
  try {
    const [s, d] = await Promise.allSettled([api("/api/ui/station"), api("/api/ui/today")]);
    if (d.status === "fulfilled") renderToday(d.value);
    if (s.status === "fulfilled") {
      renderStation(s.value);
    } else {
      unreachable();
      if (failures === 4) toast(`Something went wrong talking to this page's server. ${s.reason.message}`, "err", 6000);
    }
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

// ---- the two actions

async function send(path, body, dialog) {
  if (busy) return false;
  busy = true;
  try {
    const r = await api(path, { method: "POST", body: JSON.stringify(body) });
    dialog.close();
    toast(r.message || "Done.", "ok", 7000);
    poll();
    return true;
  } catch (e) {
    toast(e.message, "err", 7000);
    return false;
  } finally {
    busy = false;
  }
}

function wireDialogs() {
  const stopD = $("stopDialog");
  const noteD = $("noteDialog");
  act("stop").addEventListener("click", () => stopD.showModal());
  act("stopCancel").addEventListener("click", () => stopD.close());
  act("stopConfirm").addEventListener("click", () => send("/api/ui/stop", { episode: today && today.episode }, stopD));
  act("note").addEventListener("click", () => {
    noteD.showModal();
    $("noteText").focus();
  });
  act("noteCancel").addEventListener("click", () => noteD.close());
  act("noteSave").addEventListener("click", async () => {
    const t = $("noteText").value.trim();
    if (!t) {
      toast("Write the note first.", "err");
      return;
    }
    if (await send("/api/ui/note", { episode: today && today.episode, text: t }, noteD)) $("noteText").value = "";
  });
}

async function start() {
  const s = await api("/api/ui/session");
  csrf = s.csrf;
  text("version", s.version);
  if (s.station) text("station", s.station);
  if (s.show) showName = s.show;
  text("epTitle", showName);
  document.title = `Today · ${showName}`;
  $("plainLan").hidden = !s.plainLan;
  if (s.stationAdmin) {
    const a = $("stationAdmin");
    a.href = s.stationAdmin;
    a.hidden = false;
  }
  act("signout").addEventListener("click", async () => {
    await api("/api/ui/signout", { method: "POST", body: "{}" }).catch(() => {});
    location.reload();
  });
  wireDialogs();
  document.addEventListener("visibilitychange", schedule);
  schedule();
}

start().catch((e) => toast(`Can't start the page: ${e.message}`, "err", 8000));
