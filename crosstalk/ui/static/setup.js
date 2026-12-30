// SPDX-License-Identifier: GPL-3.0-or-later
// The Setup page (U6): the README's setup, in its order, as this machine, the config and the last checks show it.
// Needs common.js and actions.js first. Everything shown is set with textContent.
"use strict";

const view = { ep: null };       // actions.js reads view.ep: Setup belongs to no episode
let setup = null;
let reading = null;
let readAgain = false;            // asked for while a read was on its way: read once more after it
let stationTimer = null;
const outputs = {};              // job name -> its output, read once it has ended

// ---- building blocks

function card(title, sub, buttons, mark) {
  const s = el("section", "card doc");
  const head = el("div", "card-head");
  head.append(el("span", "title", title), el("span", "sub", sub), headButtons(...buttons, mark));
  const body = el("div", "doc-body");
  s.append(head, body);
  return [s, body];
}

function table(cols, rows) {
  const wrap = el("div", "table-wrap");
  const t = el("table", "table");
  const tr = el("tr");
  cols.forEach((c) => tr.appendChild(el("th", "", c)));
  t.appendChild(el("thead")).appendChild(tr);
  const body = t.appendChild(el("tbody"));
  for (const r of rows) {
    const row = el("tr", r.flagged ? "flagged" : "");
    for (const c of r.cells) {
      const td = el("td", (c && c.cls) || "");
      const v = c && c.v !== undefined ? c.v : c;
      if (v instanceof Node) td.appendChild(v);
      else if (Array.isArray(v)) v.filter(Boolean).forEach((n) => td.append(n));
      else td.textContent = v == null ? "" : String(v);
      row.appendChild(td);
    }
    body.appendChild(row);
  }
  wrap.appendChild(t);
  return wrap;
}

const mono = (v) => ({ v, cls: "mono" });
const ok = () => badge("ok", "solid");
const stepMark = (ready, todo) => badge(ready ? "ready" : `${todo || 1} to do`, ready ? "solid" : "danger");
const whenOf = (s) => (s ? new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }) : "");

function note(textValue) {
  return el("p", "note-text", textValue);
}

function grey(b, why) {
  b.disabled = true;
  b.title = why;
  return b;
}

// ---- the steps

function stepMachine(g) {
  const bad = g.machine.filter((r) => !r.ok).length;
  const [s, body] = card("1 · This machine", "what the kit needs installed", [], stepMark(!bad, bad));
  body.appendChild(table(["Tool", "Path", "Version", ""], g.machine.map((r) => ({
    flagged: !r.ok,
    cells: [r.tool, mono(r.path || r.fix || "not found"), mono(r.version || "—"), r.ok ? ok() : badge("missing", "danger")],
  }))));
  return s;
}

function stepConfig(g) {
  const bad = g.config.filter((r) => !r.ok).length + (g.configProblem ? 1 : 0);
  const edit = plainButton(`Edit ${baseName(g.configFile)}`, () => openEditor("config", { setup: true }));
  const ids = actButton("List show and persona ids", () => runAction({ action: "ids" }));
  const [s, body] = card("2 · The config", `${baseName(g.configFile)} · every key has a comment`, [edit, ids],
                         stepMark(!bad, bad));
  if (g.configProblem) {
    const a = el("div", "alert");
    a.append(el("b", "", "The config on disk doesn't load. "), document.createTextNode(
      `${g.configProblem}. Everything else on this page goes on with the last version that loaded.`));
    body.appendChild(a);
  }
  body.appendChild(table(["Key", "Value", ""], g.config.map((r) => ({
    flagged: !r.ok, cells: [mono(r.key), mono(r.value || "not set"), r.ok ? ok() : badge("not set", "danger")],
  }))));
  body.appendChild(note("The editor keeps the file's comments: it is the file, as text. A save that doesn't parse as "
                        + "TOML is refused; one the kit can't load is saved and its problem shown here."));
  return s;
}

const LOGIN = {
  prep: ["Prep", "uploads, deletions, checks, the voices", "admin"],
  air: ["Air", "the on-air run only", "read, air"],
};

function stepLogins(g) {
  const bad = g.logins.filter((r) => !r.ok).length;
  const [s, body] = card("3 · Logins", "two operator tokens, saved to files only you can read", [], stepMark(!bad, bad));
  body.appendChild(table(["Token", "Scopes", "File", "State", ""], g.logins.map((r) => {
    const [name, what, scopes] = LOGIN[r.kind];
    const who = el("span");
    who.append(el("b", "", name), document.createTextNode(` · ${what}`));
    const pair = r.canPair ? actButton("Pair", () => askPair(r.kind, g.pairKey), "accent") : "";
    return { flagged: !r.ok, cells: [who, mono(scopes), mono(r.file || "—"),
                                     badge(r.state, r.ok ? "solid" : "danger"), { v: pair, cls: "right" }] };
  })));
  body.appendChild(note("In the station's admin: Connect › Access › Pair a device, tick the scopes shown, Make a "
                        + "pairing code. Pair asks for the six digits and runs crosstalk pair; the token goes straight "
                        + "to the file and is never shown."));
  return s;
}

function voiceCell(h) {
  if (h.voiceOk) return mono(`${h.engine} · ${h.voice}`);
  const span = el("span", "mono", "—");
  if (h.voiceProblem) span.title = h.voiceProblem;
  return span;
}

function stepHosts(g) {
  const bad = g.hosts.filter((h) => !(h.noteOk && h.voiceOk)).length;
  const rules = g.rules.editable ? plainButton("Edit house rules", () => openEditor("rules", { setup: true, title: "Edit" })) : null;
  const say = actButton("Record a test line", askSay);
  const ready = !!(g.steps && g.steps[3]);          // the server's count: notes, voices, and a passing check
  const [s, body] = card("4 · Hosts", "one [cast.TAG] each: persona, character note, voice", [rules, say],
                         stepMark(ready, bad || 1));
  const checked = g.hosts.some((h) => h.voiceOk !== null && h.voiceOk !== undefined);
  body.appendChild(table(["Tag", "Name", "Persona", "On the station", "Character note", "Voice", ""], g.hosts.map((h) => {
    const on = h.onStation === true ? badge("yes", "solid") : h.onStation === false ? badge("missing", "danger")
      : el("span", "note-text", checked ? "—" : "not checked");
    const noteCell = h.noteOk ? mono(h.note) : mono([h.note || "not set", " ", badge("missing", "danger")]);
    const edit = plainButton("Edit note", () => openEditor(`note:${h.tag}`, { setup: true, title: "Edit" }));
    if (!h.noteEditable) grey(edit, "This note isn't set, or isn't inside the config's folder: edit it in a text editor.");
    const listen = plainButton("Listen", () => openTake(h));
    if (!h.take) grey(listen, "No test line for this host yet: Record a test line first.");
    const btns = el("span", "row-btns");
    btns.append(edit, listen);
    return { flagged: !(h.noteOk && h.voiceOk !== false && h.onStation !== false),
             cells: [mono(h.tag), `${h.name || ""}${h.anchor ? " · anchor" : ""}`, mono(h.persona || "—"), on, noteCell,
                     voiceCell(h), { v: btns, cls: "right" }] };
  })));
  const said = g.said && g.said.line ? ` Last line: “${g.said.line}”.` : "";
  body.appendChild(note("Record a test line runs crosstalk check --say with a line you type; each host's take lands in "
                        + `check-voices/ and plays here. Run Check (step 6) to fill in the station's side.${said}`));
  return s;
}

const STATE_MARK = { ok: () => ok(), problem: () => badge("problem", "danger"), yours: () => badge("yours", ""),
                     unknown: () => badge("not checked", "") };

function stepStation(g) {
  const air = g.checks.aircheck;
  const problems = g.station.filter((r) => r.state === "problem").length;
  const link = g.stationAdmin ? el("a", "btn sm", "Open the station admin") : null;
  if (link) {
    link.href = g.stationAdmin;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  const mark = !air || !air.reported ? badge("not checked", "")
    : problems ? badge(problems === 1 ? "1 problem" : `${problems} problems`, "danger")
    : air.failed ? badge("failed", "danger") : badge("checked", "solid");
  const [s, body] = card("5 · Station setup", "in the station's admin · checked by air check where it can be", [link], mark);
  body.appendChild(table(["What", "How the page knows", ""], g.station.map((r) => {
    const what = r.problem ? [el("div", "", r.what), el("div", "note-text", r.problem)] : r.what;
    return { flagged: r.state === "problem", cells: [what, r.how, r.state ? STATE_MARK[r.state]() : badge("not checked", "")] };
  })));
  if (!air || !air.reported) body.appendChild(note("Run air check (step 6) to fill these in."));
  return s;
}

function stepCheck(g) {
  const runs = [["check", "Check"], ["aircheck", "Air check"]];
  const fails = runs.filter(([k]) => g.checks[k] && g.checks[k].failed).length;
  const none = runs.filter(([k]) => !g.checks[k] || !g.checks[k].reported).length;
  const mark = fails ? badge(`${fails} failed`, "danger") : none ? badge("not run", "") : badge("passed", "solid");
  const [s, body] = card("6 · Check", "crosstalk check and air check, as the README runs them", [
    actButton("Run check", () => runAction({ action: "selfcheck" })),
    actButton("Run air check", () => runAction({ action: "aircheck" })),
  ], mark);
  for (const [k, label] of runs) {
    const run = g.checks[k];
    if (!run) {
      body.appendChild(note(`${label}: not run yet.`));
      continue;
    }
    const state = run.reported ? (run.failed ? "found problems" : "passed") : run.why || "no report";
    body.appendChild(el("p", "note-text", `${label} · ${whenOf(run.started)} · ${state}`));
    body.appendChild(el("pre", "job-out", outputs[run.name] || (run.ended ? "Reading…" : "Running: see the strip above.")));
  }
  body.appendChild(note("Fix every FAIL and PROBLEM before the first show. Both run through the strip above, one "
                        + "action at a time, as on the Episodes page."));
  return s;
}

function firstRun(g) {
  if (g.configExists) {
    const [s, body] = card("2 · The config", `${baseName(g.configFile)} doesn't load`, [
      plainButton(`Edit ${baseName(g.configFile)}`, () => openEditor("config", { setup: true })),
    ], badge("1 to do", "danger"));
    body.appendChild(el("div", "alert", g.configProblem || "The config doesn't load."));
    body.appendChild(note("Fix it here and save: the rest of the page opens as soon as it loads."));
    return s;
  }
  const start = plainButton("Start from the example", startFromExample, "accent");
  if (!g.example) grey(start, "The example isn't beside the kit: copy it from the kit's repository.");
  const [s, body] = card("No config yet", baseName(g.configFile), [start], badge("1 to do", "danger"));
  body.appendChild(note(`There's no ${baseName(g.configFile)} yet. Start from the example: it has every key, each with a `
                        + "comment saying what it does. The page copies it and opens it in the editor; nothing else is made."));
  body.appendChild(note("Started with no config, the page opens here and nowhere else until the config loads."));
  return s;
}

function baseName(p) {
  return (p || "crosstalk.toml").split(/[\\/]/).pop();
}

// ---- questions and listening

async function askPair(kind, pairKey) {
  const code = formInput("text", "", { inputmode: "numeric", maxlength: "6", autocomplete: "one-time-code",
                                       pattern: "[0-9]{6}", placeholder: "123456" });
  const [name, , scopes] = LOGIN[kind];
  const yes = await askFirst(`Pair the ${name.toLowerCase()} token`, [
    `In the station's admin: Connect › Access › Pair a device, tick ${scopes}, Make a pairing code. It works once, `
    + "for five minutes.",
    formField("Pairing code", code, "Six digits. Sent to crosstalk pair on its input: never on a command line or in a log."),
  ], "Pair");
  const value = code.value.trim();
  code.value = "";
  if (!yes) return;
  if (!/^[0-9]{6}$/.test(value)) {
    toast("A pairing code is six digits.", "err");
    return;
  }
  runAction({ action: "pair", kind, code: value, pairKey });   // the station this dialog was opened for
}

async function askSay() {
  const line = formInput("text", "This is a test of the Crosstalk voices.", { maxlength: "200" });
  const yes = await askFirst("Record a test line", [
    "Each host says this line in their own voice, through the voice backend the config names. Takes land in "
    + "check-voices/ beside the config, one per host, replacing the last ones.",
    formField("Line", line, "One line, at most 200 characters."),
  ], "Record");
  if (yes) runAction({ action: "say", line: line.value });
}

function openTake(h) {
  const d = $("listenDialog");
  const a = $("listenAudio");
  text("listenTitle", `${h.tag} · test line`);
  text("listenNote", `${h.name || h.tag}'s take from check-voices/, made ${new Date(h.take * 1000).toLocaleString()}.`);
  a.src = `/api/ui/take?tag=${encodeURIComponent(h.tag)}&at=${encodeURIComponent(h.take)}`;
  d.showModal();
  a.play().catch(() => {});
}

async function startFromExample() {
  try {
    const r = await api("/api/ui/setup/start", { method: "POST", body: "{}" });
    toast(r.message);
  } catch (e) {
    toast(e.message, "err", 8000);
    return;
  }
  await load();
  openEditor("config", { setup: true, title: "Make it yours" });
}

// ---- reading and drawing

async function readOutputs(g) {
  const want = Object.values(g.checks || {}).filter((r) => r && r.ended && !(r.name in outputs));
  await Promise.all(want.map(async (r) => {
    try {
      outputs[r.name] = (await api(`/api/ui/job?name=${encodeURIComponent(r.name)}`)).output || "No output.";
    } catch (e) {
      outputs[r.name] = `Can't read its output: ${e.message}`;
    }
  }));
}

function draw() {
  const g = setup;
  const box = $("setupBody");
  const parts = [stepMachine(g)];
  if (g.setupOnly) parts.push(firstRun(g));
  else parts.push(stepConfig(g), stepLogins(g), stepHosts(g), stepStation(g), stepCheck(g));
  box.replaceChildren(...parts);
  const count = $("readyCount");
  count.hidden = false;
  count.textContent = `${g.ready} of ${g.of} steps ready`;
  text("station", g.stationName || "Crosstalk");
  const admin = $("stationAdmin");
  if (g.stationAdmin) {
    admin.href = g.stationAdmin;
    admin.hidden = false;
  } else {
    admin.hidden = true;
  }
  paintSetupCount(g);
  paintButtons();
}

async function load() {
  if (reading) {
    readAgain = true;
    return reading;
  }
  reading = (async () => {
    try {
      const g = await api("/api/ui/setup");
      if (!g.setupOnly) await readOutputs(g);
      setup = g;
      $("setupError").hidden = true;
      draw();
      if (!g.setupOnly && !stationTimer) {
        readStation();
        stationTimer = setInterval(readStation, 5000);
      }
    } catch (e) {
      const err = $("setupError");
      err.hidden = false;
      err.textContent = `Can't read the setup: ${e.message}`;
    } finally {
      reading = null;
      if (readAgain) {
        readAgain = false;
        load();
      }
    }
  })();
  return reading;
}

async function main() {
  try {
    await startShell();
  } catch (e) {
    return;
  }
  act("listenClose").addEventListener("click", () => $("listenDialog").close());
  $("listenDialog").addEventListener("close", () => $("listenAudio").pause());
  startActions(() => load());
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") load(); });
  setInterval(() => { if (document.visibilityState === "visible") load(); }, 15000);   // edits made elsewhere
  load();
}

main();
