// SPDX-License-Identifier: GPL-3.0-or-later
// The Today page. Polls this server (never the station directly) every 3 s while the tab is visible,
// as Subwave's Dash does. No framework, no build step. Everything shown is set with textContent.
"use strict";

const $ = (name) => document.querySelector(`[data-bind="${name}"]`);
const act = (name) => document.querySelector(`[data-action="${name}"]`);
let csrf = null;
let failures = 0;
let timer = null;
const inFlight = {};     // per read: one at a time, so a slow one never stacks up or blocks the other
let showName = "Crosstalk";
let station = null;      // the last station read, for the runner card
let today = null;        // the last episode read
let todayOk = true;      // false while the last episode read failed: what's shown is stale
const pending = {};      // per action: its request is on its way
const target = {};       // per dialog: the episode it was opened for

const STATE = {
  "not uploaded": ["Not uploaded", ""],
  "not in upload": ["Not in the upload", ""],
  removed: ["Removed from the station", ""],
  pressing: ["Pressing…", "accent"],
  uploaded: ["Uploaded", "ink"],
  pressed: ["Pressed", "accent"],
  uncertain: ["Press uncertain", "danger"],
  "on air": ["On air", "accent"],
  heard: ["Heard · run stopped", "ink"],
  "not heard": ["Pressed, not heard", "danger"],
  finished: ["Played", "solid"],
  missed: ["Missed", "danger"],
  stopped: ["Stopped", "danger"],
};
const BUSY = { run: "Running", upload: "Uploading", cleanup: "Cleaning up" };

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
    text("clock", clockOf(at.getTime()).slice(0, 5));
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
  const zoneChanged = !today || today.timezone !== d.timezone;
  today = d;
  todayOk = true;
  if (zoneChanged && station && station.stationAt) text("clock", clockOf(Date.parse(station.stationAt)).slice(0, 5));
  const err = $("todayError");
  err.hidden = !d.error;
  err.textContent = d.error || "";
  act("note").disabled = act("stop").disabled = !d.episode;

  if (!d.episode) {
    text("epTitle", showName);
    text("epLede", "No episode is coming up.");
    const folder = d.folder || "episodes";
    text("nothingWhy", d.error ? "Fix what the red box says, then restart crosstalk ui."
      : `No episode folder for today (${d.today || "?"}) or later in the folder "${folder}". `
        + `Make one with: python3 -m crosstalk new YYYY-MM-DD --root <the path to "${folder}">`);
    show("nothing", true);
    ["pipelineCard", "boardRow", "runnerRow", "activityCard"].forEach((n) => show(n, false));
    renderCountdown();
    return;
  }
  show("nothing", false);
  text("epTitle", `${showName}, ${longDate(d.episode)}`);
  text("epLede", d.isToday
    ? "Today's episode, from plan to air. Send the producer a note at any time, and stop the show if you need to."
    : `The next episode to air. There is none today (${d.today}).`);
  const have = Array.isArray(d.parts);
  ["pipelineCard", "boardRow", "runnerRow", "activityCard"].forEach((n) => show(n, have));
  renderCountdown();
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
    const count = s.of ? `${s.count} of ${s.of} parts` : (s.note || (s.done ? "done" : "not yet"));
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
    tr.appendChild(partButton(r.hasScript, "Script", () => openScript(r.part)));
    tr.appendChild(partButton(r.hasAudio, "Listen", () => openListen(r.part)));
    body.appendChild(tr);
  }
}

function partButton(have, label, onClick) {
  const td = el("td");
  if (!have) {
    td.appendChild(el("span", "note-text", "—"));
    return td;
  }
  const b = el("button", "btn sm", label);
  b.type = "button";
  b.addEventListener("click", onClick);
  td.appendChild(b);
  return td;
}

function partUrl(n, kind) {
  return `/api/ui/part?episode=${encodeURIComponent(today.episode)}&part=${n}&kind=${kind}`;
}

let scriptAsk = 0;      // a slow answer for an earlier part must not land in a newer dialog

async function openScript(n) {
  const d = $("scriptDialog");
  const ask = ++scriptAsk;
  text("scriptTitle", `Part ${n} · script · ${longDate(today.episode)}`);
  text("scriptText", "loading…");
  d.showModal();
  try {
    const r = await api(partUrl(n, "script"));
    if (ask === scriptAsk) text("scriptText", r.text + (r.truncated ? "\n\n[… the rest is too long to show here]" : ""));
  } catch (e) {
    if (ask === scriptAsk) text("scriptText", `Can't read the script: ${e.message}`);
  }
}

function openListen(n) {
  const d = $("listenDialog");
  const a = $("listenAudio");
  const row = (today.parts || []).find((r) => r.part === n) || {};
  text("listenTitle", `Part ${n} · listen · ${longDate(today.episode)}`);
  text("listenNote", `Playing ${row.audioName || "the recording"} from this machine, as the recorder made it. `
    + "The station levels uploads itself.");
  a.src = partUrl(n, "audio");
  d.showModal();
  a.play().catch(() => {});      // the browser may want a click on the player first
}

// ---- the countdown to the next episode's first part

function span(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return `${d} d ${h} h`;
  if (h) return `${h} h ${String(m).padStart(2, "0")} min`;
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

function renderCountdown() {
  const d = today;
  if (!d || !d.episode || !d.airAt) {
    text("toAir", "—");
    text("toAirSub", "next episode");
    return;
  }
  const rows = (d.parts || []).filter((r) => r.state !== "not in upload");
  const has = (...states) => rows.some((r) => states.includes(r.state));
  const all = (...states) => rows.length > 0 && rows.every((r) => states.includes(r.state));
  const left = d.airAt - Date.now();
  text("toAirSub", `first part ${clockOf(d.airAt)}`);
  let label;
  if (has("on air")) label = "On air now";
  else if (has("uncertain", "not heard")) label = "Check the board";
  else if (has("stopped", "missed", "heard")) label = has("finished", "heard") ? "Stopped partway" : "Didn't air";
  else if (has("pressing", "pressed")) label = "Starting: queued";
  else if (all("finished")) label = "Aired";
  else if (has("removed")) label = has("finished") ? "Stopped partway" : "Didn't air";   // cleaned up unplayed
  else if (left > 0) label = `in ${span(left)}`;
  else label = has("finished") ? "Between parts" : "Due now";
  text("toAir", label);
}

function renderRunner() {
  if (!today || !today.runner) return;
  const r = today.runner;
  const state = $("runState");
  state.replaceChildren(r.busy ? badge(BUSY[r.busy] || r.busy, "accent", true) : badge("Not running"));
  if (r.busy && r.since) state.appendChild(el("span", "note-text", ` since ${clockOf(r.since * 1000)}`));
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
    .concat(notes.map((n) => ({ t: Date.parse(n.at || "") || 0, when: whenOf(n.at), who: "Note", kind: "accent",
                                what: n.text })))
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

function stale(e) {
  if (!todayOk) return;
  todayOk = false;
  const err = $("todayError");
  err.hidden = false;
  err.textContent = today ? `Can't read the episode right now (${e.message}). What you see is from before ${clockOf(Date.now())}.`
    : `Can't read the episode folders (${e.message}).`;
}

function read(name, path, onOk, onErr) {
  if (inFlight[name]) return;
  inFlight[name] = true;
  api(path).then(onOk, onErr).finally(() => { inFlight[name] = false; });
}

function poll() {
  // Each read renders when it lands: a slow station never holds up the episode, or the other way round.
  read("station", "/api/ui/station", renderStation, (e) => {
    unreachable();
    if (failures === 4) toast(`Something went wrong talking to this page's server. ${e.message}`, "err", 6000);
  });
  read("today", "/api/ui/today", renderToday, stale);
}

let ticker = null;

function schedule() {
  clearInterval(timer);
  clearInterval(ticker);
  timer = ticker = null;
  if (document.visibilityState === "visible") {
    poll();
    timer = setInterval(poll, 3000);
    ticker = setInterval(renderCountdown, 1000);
  }
}

// ---- the two actions

async function send(action, path, body, dialog) {
  if (pending[action]) {
    toast("Still sending the last one…", "err");
    return false;
  }
  pending[action] = true;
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
    pending[action] = false;
  }
}

function openDialog(dialog, which) {
  // The dialog acts on the episode shown when it opened, and says which one, even if the page moves on.
  target[which] = today && today.episode;
  text(`${which}For`, target[which] ? longDate(target[which]) : "");
  dialog.showModal();
}

function wireDialogs() {
  const stopD = $("stopDialog");
  const noteD = $("noteDialog");
  act("stop").addEventListener("click", () => openDialog(stopD, "stop"));
  act("stopCancel").addEventListener("click", () => stopD.close());
  act("stopConfirm").addEventListener("click", () => send("stop", "/api/ui/stop", { episode: target.stop }, stopD));
  act("note").addEventListener("click", () => {
    openDialog(noteD, "note");
    $("noteText").focus();
  });
  act("noteCancel").addEventListener("click", () => noteD.close());
  act("scriptClose").addEventListener("click", () => $("scriptDialog").close());
  const listenD = $("listenDialog");
  act("listenClose").addEventListener("click", () => listenD.close());
  listenD.addEventListener("close", () => {        // stop the preview when the dialog goes, however it goes
    const a = $("listenAudio");
    a.pause();
    a.removeAttribute("src");
    a.load();
  });
  act("noteSave").addEventListener("click", async () => {
    const t = $("noteText").value;
    if (!t.trim()) {
      toast("Write the note first.", "err");
      return;
    }
    if (await send("note", "/api/ui/note", { episode: target.note, text: t }, noteD)) $("noteText").value = "";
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
