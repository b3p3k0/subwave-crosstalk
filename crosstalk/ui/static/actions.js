// SPDX-License-Identifier: GPL-3.0-or-later
// The Episodes page's actions (U5): each runs a crosstalk command on this machine and shows its output; the
// plain text editor; the questions an action asks first. Needs common.js first; episodes.js calls in here.
// Everything shown is set with textContent.
"use strict";

let jobNow = null;          // the action running now, if any (from any tab of the page)
let jobLast = null;         // the last one, for the strip once it has ended
let jobTimer = null;
let jobDone = null;         // called when an action ends: the page reads its folder again
const ACT_BUTTONS = new Set();

// ---- asking first

function askFirst(title, nodes, okLabel, kind) {
  const d = $("askDialog");
  text("askTitle", title);
  const body = $("askBody");
  body.replaceChildren(...nodes.map((n) => (typeof n === "string" ? el("p", "", n) : n)));
  const ok = act("askOk");
  ok.hidden = !okLabel;
  ok.textContent = okLabel || "OK";
  ok.className = `btn ${kind || "accent"}`;
  act("askCancel").textContent = okLabel ? "Cancel" : "Close";
  return new Promise((resolve) => {
    const done = (v) => {
      ok.onclick = null;
      d.onclose = null;
      if (d.open) d.close();
      resolve(v);
    };
    ok.onclick = () => done(true);
    act("askCancel").onclick = () => done(false);
    d.onclose = () => done(false);
    d.showModal();
    (okLabel ? ok : act("askCancel")).focus();
  });
}

function formField(label, input, desc) {
  const f = el("label", "field");
  f.appendChild(el("span", "", label));
  f.appendChild(input);
  if (desc) f.appendChild(el("span", "field-desc", desc));
  return f;
}

function formInput(type, value, attrs) {
  const i = el("input", "input");
  i.type = type;
  if (value != null) i.value = value;
  Object.entries(attrs || {}).forEach(([k, v]) => i.setAttribute(k, v));
  return i;
}

function switchBox(label, on) {
  const l = el("label", "switch");
  const i = formInput("checkbox");
  i.checked = !!on;
  l.append(i, el("span", "track"), el("span", "", label));
  return [l, i];
}

// ---- running an action

function actButton(label, run, cls) {
  const b = el("button", `btn sm ${cls || ""}`.trim(), label);
  b.type = "button";
  b.addEventListener("click", run);
  b.disabled = !!jobNow;        // painted now; paintButtons keeps it right once it is on the page
  b.title = jobNow ? `${jobNow.label} is running: one action at a time` : "";
  ACT_BUTTONS.add(b);
  return b;
}

function paintButtons() {
  for (const b of [...ACT_BUTTONS]) {
    if (!b.isConnected) { ACT_BUTTONS.delete(b); continue; }
    b.disabled = !!jobNow;
    b.title = jobNow ? `${jobNow.label} is running: one action at a time` : "";
  }
}

async function runAction(body) {
  try {
    const r = await api("/api/ui/action", { method: "POST", body: JSON.stringify(body) });
    jobNow = r.job;
    jobLast = r.job;
    drawStrip(true);
    pollJobs();
  } catch (e) {
    toast(e.message, "err", 8000);
  }
}

function elapsed(job) {
  const s = Math.max(0, Math.round(((job.ended || Date.now() / 1000)) - job.started));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

function outcome(job) {
  if (job.running) return ["running", "accent"];
  if (job.code === 0) return [job.cancelled ? "done (the cancel came too late)" : "done", "solid"];
  if (job.cancelled) return ["cancelled", "danger"];
  if (job.code == null) return ["ended, exit unknown", "danger"];
  return [`failed (exit ${job.code})`, "danger"];
}

function drawStrip(open) {
  const box = $("jobStrip");
  if (!box) return;
  const job = jobNow || jobLast;
  box.hidden = !job;
  if (!job) return;
  const keepOpen = open || (box.querySelector("details") || {}).open;
  box.replaceChildren();
  const head = el("div", "job-head");
  const [word, kind] = outcome(job);
  head.append(badge(word, kind, job.running), el("b", "", job.label),
              el("span", "note-text", `${job.episode && job.episode !== view.ep ? `${job.episode} · ` : ""}${elapsed(job)}`));
  const grow = el("span", "grow");
  head.appendChild(grow);
  const station = job.action === "upload" || job.action === "cleanup";
  if (job.running && !(job.cancelled && station)) {
    const c = el("button", "btn sm danger", job.cancelled ? "Stop" : "Cancel");
    c.type = "button";
    c.addEventListener("click", async () => {
      const yes = await askFirst(job.cancelled ? `Stop ${job.label} now?` : `Cancel ${job.label}?`, [
        job.cancelled ? "It hasn't stopped after the Ctrl-C. Stopping it now ends it at once, without its tidying up."
        : job.action === "upload" ? "The command gets a Ctrl-C and finishes the part it is sending, then takes back "
          + "everything it sent. It is never cut short, so a slow station can take a while; the strip says when it has ended."
        : station ? "The command gets a Ctrl-C and stops between deletions, so some parts may still be on the station. "
          + "Run Clean up again afterwards; it skips the parts already gone."
        : "The command gets a Ctrl-C and tidies up after itself (a recording keeps the takes it finished). If it "
          + "hasn't stopped 20 seconds later, it is killed."], job.cancelled ? "Stop it" : "Cancel it", "danger");
      if (!yes) return;
      try {
        const r = await api("/api/ui/cancel", { method: "POST", body: JSON.stringify({ name: job.name, force: !!job.cancelled }) });
        toast(r.message);
      } catch (e) {
        toast(e.message, "err");
      }
    });
    head.appendChild(c);
  }
  const hist = el("button", "btn sm ghost", "Earlier");
  hist.type = "button";
  hist.addEventListener("click", showHistory);
  head.appendChild(hist);
  box.appendChild(head);
  const det = el("details", "job-det");
  det.open = keepOpen;
  det.appendChild(el("summary", "", job.command));
  const out = el("pre", "job-out", job.output || (job.running ? "Waiting for output…" : "No output."));
  det.appendChild(out);
  if (job.cut) det.insertBefore(el("p", "note-text", "Only the end of the output is shown."), out);
  box.appendChild(det);
  out.scrollTop = out.scrollHeight;
}

async function pollJobs() {
  clearTimeout(jobTimer);
  try {
    const r = await api(`/api/ui/jobs${view.ep ? `?episode=${encodeURIComponent(view.ep)}` : ""}`);
    const was = jobNow;
    jobNow = r.running;
    if (jobNow) jobLast = jobNow;
    else if (was) {
      const fin = await api(`/api/ui/job?name=${encodeURIComponent(was.name)}`);
      jobLast = fin;
      const [word, kind] = outcome(fin);
      toast(`${fin.label}: ${word}`, kind === "danger" ? "err" : "ok", 6000);
      if (jobDone) jobDone(fin);
    } else if (!jobLast && r.history.length) {
      jobLast = await api(`/api/ui/job?name=${encodeURIComponent(r.history[0].name)}`);
    }
    drawStrip(false);
    paintButtons();
  } catch (e) {
    // the next poll tries again
  }
  if (document.visibilityState === "visible") jobTimer = setTimeout(pollJobs, jobNow ? 1500 : 10000);
}

async function showHistory() {
  let r;
  try {
    r = await api(`/api/ui/jobs${view.ep ? `?episode=${encodeURIComponent(view.ep)}` : ""}`);
  } catch (e) {
    toast(e.message, "err");
    return;
  }
  const ul = el("ul", "job-list");
  if (!r.history.length) ul.appendChild(el("li", "note-text", "No actions yet."));
  for (const j of r.history) {
    const li = el("li");
    const [word, kind] = outcome(j);
    const b = el("button", "linkish", `${j.label}`);
    b.type = "button";
    b.addEventListener("click", async () => {
      const full = await api(`/api/ui/job?name=${encodeURIComponent(j.name)}`).catch((e) => ({ output: e.message }));
      askFirst(`${j.label} · ${new Date(j.started * 1000).toLocaleString()}`,
          [el("p", "note-text mono", full.command || ""), el("pre", "job-out", full.output || "No output.")]);
    });
    li.append(badge(word, kind), b, el("span", "note-text", `${j.episode || ""} · ${new Date(j.started * 1000).toLocaleString()}`));
    ul.appendChild(li);
  }
  askFirst(view.ep ? `Actions for ${shortDate(view.ep)}` : "Actions", [ul]);
}

// ---- the plain text editor

let editing = null;
let editTicket = 0;           // the newest editor asked for; an older answer arriving late is dropped

async function openEditor(file, opts = {}) {
  const setup = !!opts.setup;         // Setup's files: the config, a character note, the house rules
  const ep = setup ? null : view.ep;  // the episode asked about, whatever the page shows by the time it answers
  if (editing && editing.saving) {
    toast("A save is still on its way: wait a moment.", "err");
    return;
  }
  const ticket = ++editTicket;
  let f;
  try {
    f = await api(setup ? `/api/ui/setup/file?file=${encodeURIComponent(file)}`
                        : `/api/ui/file?episode=${encodeURIComponent(ep)}&file=${encodeURIComponent(file)}`);
  } catch (e) {
    if (ticket === editTicket) toast(e.message, "err", 8000);
    return;
  }
  if (ticket !== editTicket || (editing && editing.saving)) return;
  const d = $("editDialog");
  const ta = $("editText");
  editing = { ep, file, setup, name: f.name, version: f.version, start: opts.text != null ? null : f.text, max: f.maxBytes,
              discard: false, saving: false };
  ta.value = opts.text != null ? opts.text : f.text;
  text("editTitle", setup ? `${opts.title || "Edit"} · ${f.name}` : `${opts.title || "Edit"} · ${shortDate(ep)} · ${file}`);
  const notes = [];
  if (!f.exists) notes.push("A new file: Save makes it.");
  if (opts.note) notes.push(opts.note);
  if (opts.text != null && f.exists) notes.push(`Saving replaces what ${file} holds now.`);
  if (setup && file === "config") {
    notes.push("This is the config file itself, comments and all. A save that isn't TOML is refused; one the kit "
               + "can't load is saved, and Setup shows what's wrong.");
  } else if (setup) {
    notes.push("If this file changes on disk while you edit, Save says so and keeps it.");
  } else {
    if (file.endsWith(".json")) notes.push("A plan is JSON: part, minutes, panel, brief, sides, heard, facts.");
    notes.push("The producer may be working on this file too: if it changes while you edit, Save says so and keeps it.");
  }
  text("editNote", notes.join(" "));
  $("editError").hidden = true;
  sizeNote();
  d.showModal();
  ta.focus();
}

function sizeNote() {
  const n = new TextEncoder().encode($("editText").value).length;
  text("editSize", `${(n / 1024).toFixed(1)} of ${Math.round((editing ? editing.max : 262144) / 1024)} KB`);
}

function dirty() {
  return editing && (editing.start === null || $("editText").value !== editing.start);
}

async function saveEditor() {
  if (!editing || editing.saving) return;
  const err = $("editError");
  const save = act("editSave");
  const ta = $("editText");
  const sent = ta.value;
  const mine = editing;          // this save belongs to this editor, whatever opens after it
  mine.saving = true;
  save.disabled = true;
  act("editCancel").disabled = true;
  ta.readOnly = true;            // what is saved is what is on screen
  try {
    const r = await api(mine.setup ? "/api/ui/setup/file" : "/api/ui/file", { method: "POST", body: JSON.stringify(
      mine.setup ? { file: mine.file, name: mine.name, text: sent, version: mine.version }
                 : { episode: mine.ep, file: mine.file, text: sent, version: mine.version }) });
    mine.version = r.version;
    mine.start = sent;
    mine.saving = false;
    if (editing === mine) $("editDialog").close();
    toast(r.message, r.problem ? "err" : "ok", r.problem ? 12000 : 4000);
    if (jobDone) jobDone(null);
  } catch (e) {
    if (editing === mine) {
      err.hidden = false;
      err.textContent = e.message;
    } else {
      toast(`${mine.file}: ${e.message}`, "err", 8000);
    }
  } finally {
    mine.saving = false;
    if (editing === mine) {
      save.disabled = false;
      act("editCancel").disabled = false;
      ta.readOnly = false;
    }
  }
}

function startEditor() {
  const d = $("editDialog");
  act("editSave").addEventListener("click", saveEditor);
  act("editCancel").addEventListener("click", () => d.dispatchEvent(new Event("cancel", { cancelable: true })) && d.close());
  $("editText").addEventListener("input", () => { sizeNote(); if (editing) editing.discard = false; });
  $("editText").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "s") {
      e.preventDefault();
      saveEditor();
    }
  });
  d.addEventListener("cancel", (e) => {          // Esc or Cancel: never lose an edit by accident
    if (editing && editing.saving) {
      e.preventDefault();
      return;
    }
    if (dirty() && !editing.discard) {
      e.preventDefault();
      editing.discard = true;
      const err = $("editError");
      err.hidden = false;
      err.textContent = "Unsaved changes. Press Cancel again to throw them away.";
    }
  });
}

// ---- the actions, as each tab offers them

function nextPart(parts) {
  return parts.length ? Math.max(...parts) + 1 : 1;
}

async function askWrite(n) {
  const ep = view.ep;
  const seed = formInput("number", "", { min: "0", step: "1", placeholder: "random" });
  const temp = formInput("number", "", { min: "0", max: "2", step: "0.05", placeholder: "the config's" });
  const yes = await askFirst(`Write a draft of part ${n}`, [
    `Runs crosstalk write with plans/part${n}.json. The draft lands in writing/ beside the others; a seed that part already has is refused, so nothing is replaced.`,
    formField("Seed", seed, "Leave empty for a new one. The same seed, plan and settings give the same draft."),
    formField("Temperature", temp, "Leave empty for the config's."),
  ], "Write");
  if (!yes) return;
  const body = { action: "write", episode: ep, part: n };
  if (seed.value !== "") body.seed = Number(seed.value);
  if (temp.value !== "") body.temperature = Number(temp.value);
  runAction(body);
}

async function askRecord(n, again) {
  const ep = view.ep;
  const yes = await askFirst(`${again ? "Record again" : "Record"}: part ${n}`, [
    `Runs crosstalk render on script/part${n}.txt with the hosts' voices, then masters it into audio/part${n}/. `
    + "Takes already recorded for unchanged sentences are kept, so a re-record after a small edit is quick.",
    "Nothing is sent to air: upload is its own step.",
  ], "Record");
  if (yes) runAction({ action: "record", episode: ep, part: n });
}

async function askSources() {
  const ep = view.ep;
  const title = formInput("text", "", { maxlength: "200", placeholder: `${showName}, ${longDate(view.ep)}` });
  const [noAudioBox, noAudio] = switchBox("Without the joined recording (episode.mp3)");
  const yes = await askFirst("Make the sources page", [
    "Runs crosstalk sources into site/ in this episode: a transcript, the facts each part used, and the joined "
    + "recording. Before a run it includes every part; after one, only what aired.",
    formField("Title", title, "Leave empty for the show's name and the date."), noAudioBox,
  ], "Make it");
  if (!yes) return;
  const body = { action: "sources", episode: ep };
  if (title.value.trim()) body.title = title.value.trim();
  if (noAudio.checked) body.noAudio = true;
  runAction(body);
}

async function askUpload(parts) {
  const ep = view.ep;
  const yes = await askFirst(`Upload ${shortDate(ep)} to the station?`, [
    `Sends ${parts ? `${parts} part${parts === 1 ? "" : "s"}` : "the recorded parts"} to the station as jingles, `
    + "replacing any this episode uploaded before. Listeners hear nothing yet: a part plays only when the run "
    + "presses it at its time.",
    "The upload refuses if jingle rotation could play the parts on their own, or if a run holds the episode.",
  ], "Upload", "accent");
  if (yes) runAction({ action: "upload", episode: ep });
}

async function askCleanup() {
  const ep = view.ep;
  const yes = await askFirst(`Clean up ${shortDate(ep)} on the station?`, [
    "Deletes this episode's parts from the station. A part already queued still plays.",
  ], "Clean up", "danger");
  if (yes) runAction({ action: "cleanup", episode: ep });
}

async function askNewEpisode(existing) {
  if (stationZone === undefined && typeof loadList === "function") await loadList();
  let today;
  let zoneKnown = !!stationZone;
  try {
    today = new Intl.DateTimeFormat("en-CA", { timeZone: stationZone }).format(new Date());   // YYYY-MM-DD
  } catch (e) {                     // a zone this browser doesn't know
    today = new Intl.DateTimeFormat("en-CA").format(new Date());
    zoneKnown = false;
  }
  const d = new Date(`${today}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  let guess = d.toISOString().slice(0, 10);
  while (existing.includes(guess)) {
    const g = new Date(`${guess}T12:00:00Z`);
    g.setUTCDate(g.getUTCDate() + 1);
    guess = g.toISOString().slice(0, 10);
  }
  const date = formInput("date", guess, { required: "" });
  const zoneNote = zoneKnown ? "" : "This browser can't use the station's time zone: this guess uses this computer's calendar. Check it.";
  const [exBox, ex] = switchBox("Start from the example episode (a plan and a script for part 1)");
  const yes = await askFirst("New episode", [
    "Runs crosstalk new: a folder for the air date with plans/, writing/, script/, review/, audio/, air/ and a PLAN.md.",
    formField("Air date", date, zoneNote || null), exBox,
  ], "Make it");
  if (yes) runAction({ action: "new", date: date.value, fromExample: ex.checked });
}

// Human in the loop, on the Air tab. Read once per visit to the tab (it measures each recording), and again after
// an action or an approval.
let approvalCache = null;
const heard = new Set();          // checksums listened to on this page
let shownSums = null;             // the checksums the card last showed, per episode

function forgetApproval() {
  approvalCache = null;
}

async function approvalCard(box) {
  const card = el("div", "doc");
  const head = el("div", "card-head");
  head.append(el("span", "title", "Human in the loop"), el("span", "sub", "air/approved.json"));
  card.appendChild(head);
  const body = el("div", "doc-body");
  card.appendChild(body);
  box.appendChild(card);
  let a;
  const ep = view.ep;
  try {
    if (!approvalCache || approvalCache.ep !== ep || Date.now() - approvalCache.at > 30000) {
      approvalCache = { ep, at: Date.now(), data: api(`/api/ui/approval?episode=${encodeURIComponent(ep)}`) };
    }
    a = await approvalCache.data;
  } catch (e) {
    forgetApproval();
    body.appendChild(el("p", "note-text err", e.message));
    return;
  }
  if (a.error) {
    body.appendChild(el("div", "alert", a.error));
    return;
  }
  const sums = a.parts.map((p) => p.sha256).join(",");
  if (shownSums && shownSums.ep === ep && shownSums.sums !== sums) {
    body.appendChild(el("div", "alert", "The recordings changed while this page was open. Listen again before approving."));
  }
  shownSums = { ep, sums };
  body.appendChild(el("p", "note-text", a.gate
    ? "On: upload sends only recordings a person approved here, checksum for checksum. A part recorded again needs approving again."
    : "Off ([air] human_in_the_loop in the config): upload doesn't wait for anyone. You can still approve, for the record."));
  const state = a.problem ? badge(a.parts.length ? "waiting for a person" : "nothing recorded", a.gate ? "danger" : "")
    : badge(`approved ${a.approved.at.replace("T", " ").slice(0, 16)} on ${a.approved.by}`, "solid");
  body.appendChild(state);
  if (a.problem) body.appendChild(el("p", "note-text", a.problem.charAt(0).toUpperCase() + a.problem.slice(1) + "."));
  if (a.parts.length) {
    const wrap = el("div", "table-wrap");
    const t = el("table", "table");
    const hr = el("tr");
    ["#", "Recording", "Length", "Flagged", ""].forEach((h) => hr.appendChild(el("th", "", h)));
    t.appendChild(el("thead")).appendChild(hr);
    const tb = t.appendChild(el("tbody"));
    for (const p of a.parts) {
      const tr = el("tr");
      tr.append(el("td", "num", String(p.part)), el("td", "mono", p.source), el("td", "num", length(p.seconds)),
                el("td", "num", p.flags == null ? "—" : String(p.flags)));
      const td = el("td", "right");
      const l = el("button", "btn sm", "Listen");
      l.type = "button";
      l.addEventListener("click", () => openListen(p.part, p.source, "upload", p.sha256,
                                                   () => heard.add(p.sha256)));   // counted once it really plays
      td.appendChild(l);
      tr.appendChild(td);
      tb.appendChild(tr);
    }
    wrap.appendChild(t);
    body.appendChild(wrap);
  }
  if (a.parts.length && a.problem) {
    const flagged = a.parts.reduce((s, p) => s + (p.flags || 0), 0);
    const go = actButton("Approve for upload", async () => {
      const unheard = a.parts.filter((p) => !heard.has(p.sha256)).map((p) => p.part);
      const yes = await askFirst("Approve these recordings?", [
        `You approve ${a.parts.length} recording${a.parts.length === 1 ? "" : "s"} for upload, exactly as they are now.`
        + (flagged ? ` The ears flagged ${flagged} sentence${flagged === 1 ? "" : "s"}.` : ""),
        unheard.length ? `Not listened to on this page as they are now: part${unheard.length === 1 ? "" : "s"} ${unheard.join(", ")}.`
          : "You listened to each of them as they are now.",
        "Approving sends nothing: upload is the next step.",
      ], "Approve", "accent");
      if (!yes) return;
      try {
        const r = await api("/api/ui/approve", { method: "POST", body: JSON.stringify({ episode: ep, parts: a.parts }) });
        toast(r.message);
        forgetApproval();
        if (jobDone) jobDone(null);
      } catch (e) {
        toast(e.message, "err", 8000);
      }
    }, "accent");
    body.appendChild(go);
  }
}

function plainButton(label, run, cls) {
  const b = el("button", `btn sm ${cls || ""}`.trim(), label);
  b.type = "button";
  b.addEventListener("click", run);
  return b;
}

function editButton(label, file, opts) {
  return plainButton(label, () => openEditor(file, opts));
}

function headButtons(...items) {
  const box = el("span", "head-btns");
  items.filter(Boolean).forEach((i) => box.appendChild(i));
  return box;
}

function toolbar(...items) {
  const bar = el("div", "toolbar");
  items.filter(Boolean).forEach((i) => bar.appendChild(i));
  return bar;
}

function startActions(onDone) {
  jobDone = onDone;
  startEditor();
  act("askCancel").addEventListener("click", () => $("askDialog").close());
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") pollJobs(); });
  pollJobs();
}
