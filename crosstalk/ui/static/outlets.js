// SPDX-License-Identifier: GPL-3.0-or-later
// The Outlets page: the preferred and banned lists, the Preferred only switch, and outlets seen in recent
// research that are on neither list. Changes go through the same functions as `crosstalk outlets`.
// Needs common.js first. Everything shown is set with textContent.
"use strict";

let data = null;
let busy = false;
let addKind = "preferred";
const open = new Set();     // seen rows the user expanded, kept across refreshes

function shortDay(name) {
  return /^\d{4}-\d{2}-\d{2}$/.test(name || "") ? shortDate(name) : name || "";
}

function xButton(label, onClick) {
  const b = el("button", "btn sm ghost", "×");
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.addEventListener("click", onClick);
  return b;
}

function emptyRow(cols, text) {
  const tr = el("tr");
  const td = el("td", "note-text", text);
  td.colSpan = cols;
  tr.appendChild(td);
  return tr;
}

function render(d) {
  data = d;
  if (d.timezone) stationZone = d.timezone;
  const err = $("outError");
  const msg = d.error || d.seenError
    || ((d.seenIncomplete || []).length ? `Seen in research is incomplete: ${d.seenIncomplete.join("; ")}` : "");
  err.hidden = !msg;
  err.textContent = msg;
  const sw = $("onlySwitch");
  sw.checked = !!d.preferredOnly;
  sw.disabled = !!d.error;
  text("onlyState", d.preferredOnly ? "on" : "off");
  text("prefCount", `${d.preferred.length} outlet${d.preferred.length === 1 ? "" : "s"}`);
  text("banCount", `${d.banned.length} outlet${d.banned.length === 1 ? "" : "s"}`);
  text("fileNote", `The lists live in ${d.file}, beside the config. Your producer reads it before research; `
    + "crosstalk outlets check reads it too and marks any fact that cites a banned outlet.");

  const pref = $("prefRows");
  pref.replaceChildren();
  if (!d.preferred.length) {
    pref.appendChild(emptyRow(4, d.preferredOnly ? "None yet, and Preferred only is on: the check will mark every fact."
      : "None yet. Research may cite anything that isn't banned."));
  }
  for (const e of d.preferred) {
    const tr = el("tr");
    tr.append(el("td", "ep-title", e.name || "—"), el("td", "num", e.address), el("td", "", e.why || ""));
    const x = el("td", "right");
    x.appendChild(xButton(`Take ${e.address} off the preferred list`, () => change({ op: "remove", address: e.address })));
    tr.appendChild(x);
    pref.appendChild(tr);
  }
  const ban = $("banRows");
  ban.replaceChildren();
  if (!d.banned.length) ban.appendChild(emptyRow(3, "None."));
  for (const e of d.banned) {
    const tr = el("tr");
    tr.append(el("td", "num", e.address), el("td", "", e.why || ""));
    const x = el("td", "right");
    x.appendChild(xButton(`Take ${e.address} off the banned list`, () => change({ op: "remove", address: e.address })));
    tr.appendChild(x);
    ban.appendChild(tr);
  }
  renderSeen(d);
}

function renderSeen(d) {
  text("seenSub", `outlets cited in episodes from the last ${d.seenDays || 14} days and the next ${d.seenAhead || 14} that are on neither list`);
  const body = $("seenRows");
  body.replaceChildren();
  if (!d.seen || !d.seen.length) {
    body.appendChild(emptyRow(4, "Nothing new: every outlet cited lately is on a list, or nothing was cited."));
    return;
  }
  for (const row of d.seen) {
    const key = row.address.toLowerCase();
    const isOpen = open.has(key);
    const tr = el("tr", `seen-row${isOpen ? " open" : ""}`);
    const addr = el("td", "num");
    const tog = el("button", "disclose", `${isOpen ? "▾" : "▸"} ${row.address}`);
    tog.type = "button";
    tog.setAttribute("aria-expanded", String(isOpen));
    tog.addEventListener("click", () => {
      if (open.has(key)) open.delete(key); else open.add(key);
      renderSeen(data);
    });
    addr.appendChild(tog);
    tr.append(addr, el("td", "num", `${row.count} fact${row.count === 1 ? "" : "s"}`), el("td", "num", shortDay(row.last)));
    const acts = el("td", "right");
    const p = el("button", "btn sm", "☆ Prefer");
    p.type = "button";
    p.addEventListener("click", () => openAdd("preferred", row.address));
    const b = el("button", "btn sm ghost", "⊘ Ban");
    b.type = "button";
    b.addEventListener("click", () => openAdd("banned", row.address));
    acts.append(p, document.createTextNode(" "), b);
    tr.appendChild(acts);
    body.appendChild(tr);
    if (!isOpen) continue;
    const det = el("tr", "seen-detail");
    const td = el("td");
    td.colSpan = 4;
    const t = el("table", "table inner");
    const hr = el("tr");
    ["Episode", "Fact", "What it said", "Cited as", "Other sources", "On air"].forEach((h) => hr.appendChild(el("th", "", h)));
    t.appendChild(el("thead")).appendChild(hr);
    const tb = t.appendChild(el("tbody"));
    let alone = 0;
    for (const f of row.facts) {
      const r = el("tr");
      const ep = el("td", "num");
      const link = el("a", "", shortDay(f.episode));
      link.href = `/episodes?ep=${encodeURIComponent(f.episode)}&tab=facts`;
      ep.appendChild(link);
      r.append(ep, el("td", "num", f.id), el("td", "", f.fact || "—"), el("td", "note-text", f.cited));
      const others = el("td");
      if (f.others.length) others.textContent = f.others.join(", ");
      else {
        alone += 1;
        others.appendChild(badge("none", "danger"));
      }
      r.appendChild(others);
      const air = f.aired === null ? (f.usedIn.length ? `in part ${f.usedIn.join(", ")}; can't tell if it aired` : "not used")
        : f.aired.length ? `part ${f.aired.join(", ")}` : f.usedIn.length ? `in part ${f.usedIn.join(", ")}, not aired` : "not used";
      r.appendChild(el("td", "num", air));
      tb.appendChild(r);
    }
    td.appendChild(t);
    const n = row.facts.length;
    td.appendChild(el("p", "note-text pad", alone
      ? `${n - alone} of ${n} had another source; ${alone} stood alone. Open a fact's episode to see it in context.`
      : `Every one had another source. Open a fact's episode to see it in context.`));
    det.appendChild(td);
    body.appendChild(det);
  }
}

async function load() {
  try {
    render(await api("/api/ui/outlets"));
  } catch (e) {
    const err = $("outError");
    err.hidden = false;
    err.textContent = `Can't read the outlets (${e.message}).`;
  }
}

async function change(body, done) {
  if (busy) {
    toast("Still saving the last change…", "err");
    return;
  }
  busy = true;
  try {
    const r = await api("/api/ui/outlets", { method: "POST", body: JSON.stringify(body) });
    render(r);
    toast(body.op === "remove" ? `Took ${body.address} off the list.`
      : body.op === "only" ? `Preferred only is ${body.on ? "on" : "off"}.`
      : `${body.address} is ${body.op === "prefer" ? "preferred" : "banned"}.`, "ok", 5000);
    if (done) done();
  } catch (e) {
    toast(e.message, "err", 7000);
    if (body.op === "only") $("onlySwitch").checked = !body.on;
  } finally {
    busy = false;
  }
}

function openAdd(kind, address) {
  addKind = kind;
  text("addTitle", kind === "preferred" ? "Prefer an outlet" : "Ban an outlet");
  $("addNameRow").hidden = kind !== "preferred";
  $("addAddress").value = address || "";
  $("addName").value = "";
  $("addWhy").value = "";
  act("addSave").textContent = kind === "preferred" ? "Prefer" : "Ban";
  act("addSave").className = kind === "preferred" ? "btn solid" : "btn danger";
  $("addDialog").showModal();
  (address ? $("addWhy") : $("addAddress")).focus();
}

async function start() {
  await startShell();
  act("addPreferred").addEventListener("click", () => openAdd("preferred"));
  act("addBanned").addEventListener("click", () => openAdd("banned"));
  act("addCancel").addEventListener("click", () => $("addDialog").close());
  act("addSave").addEventListener("click", () => {
    const address = $("addAddress").value.trim();
    if (!address) {
      toast("Give an address or a name.", "err");
      return;
    }
    const body = addKind === "preferred"
      ? { op: "prefer", address, name: $("addName").value, why: $("addWhy").value }
      : { op: "ban", address, why: $("addWhy").value };
    change(body, () => $("addDialog").close());
  });
  $("onlySwitch").addEventListener("change", (e) => change({ op: "only", on: e.target.checked }));
  load();
  readStation();
  let tick = setInterval(readStation, 5000);
  document.addEventListener("visibilitychange", () => {
    clearInterval(tick);
    if (document.visibilityState === "visible") {
      load();
      readStation();
      tick = setInterval(readStation, 5000);
    }
  });
}

start().catch((e) => toast(`Can't start the page: ${e.message}`, "err", 8000));
