// SPDX-License-Identifier: GPL-3.0-or-later
// The Episodes page: the list of episode folders, and one episode's tabs. Needs common.js and actions.js first.
// Everything shown is set with textContent; Markdown files are drawn by a small reader that makes headings,
// tables, lists, paragraphs, bold, italics and code, and never HTML or links.
"use strict";

const TABS = [
  ["plan", "Plan"], ["facts", "Facts and sources"], ["drafts", "Drafts"], ["script", "Script"],
  ["review", "Second opinion"], ["audio", "Audio"], ["air", "Air"], ["sources", "Sources page"],
];
const STATE = {
  "not uploaded": ["Not uploaded", ""], "not in upload": ["Not in the upload", ""],
  removed: ["Removed from the station", ""], pressing: ["Pressing…", "accent"], uploaded: ["Uploaded", "ink"],
  pressed: ["Pressed", "accent"], uncertain: ["Press uncertain", "danger"], "on air": ["On air", "accent"],
  heard: ["Heard · run stopped", "ink"], "not heard": ["Pressed, not heard", "danger"], finished: ["Played", "solid"],
  missed: ["Missed", "danger"], stopped: ["Stopped", "danger"],
};

let showName = "Crosstalk";
let list = null;           // the last list read
let view = { ep: null, tab: "plan" };
let ask = 0;               // a slow answer for an earlier view must not land in a newer one
let timer = null;
let stationTimer = null;
let partPick = {};         // per tab: the part shown

// ---- where we are

function readLocation() {
  const q = new URLSearchParams(location.search);
  const ep = q.get("ep");
  const tab = q.get("tab");
  view = { ep: /^\d{4}-\d{2}-\d{2}$/.test(ep || "") ? ep : null,
           tab: TABS.some(([k]) => k === tab) ? tab : "plan" };
}

function go(ep, tab) {
  const url = ep ? `/episodes?ep=${encodeURIComponent(ep)}&tab=${encodeURIComponent(tab || "plan")}` : "/episodes";
  history.pushState(null, "", url);
  readLocation();
  render();
}

function navLink(label, ep, tab, cls) {
  const a = el("a", cls || "", label);
  a.href = ep ? `/episodes?ep=${encodeURIComponent(ep)}&tab=${encodeURIComponent(tab || "plan")}` : "/episodes";
  a.addEventListener("click", (e) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;   // let a new tab open
    e.preventDefault();
    go(ep, tab);
  });
  return a;
}

// ---- Markdown, read safely: headings, tables, lists, paragraphs, **bold** and `code`. Never HTML, never links.

function inline(parent, s) {
  const re = /(\*\*[^*]+\*\*|`[^`]+`|(?<![\w*])\*[^*\s][^*]*\*(?![\w*]))/g;
  let last = 0;
  for (const m of s.matchAll(re)) {
    if (m.index > last) parent.appendChild(document.createTextNode(s.slice(last, m.index)));
    const t = m[0];
    parent.appendChild(t.startsWith("**") ? el("b", "", t.slice(2, -2))
      : t.startsWith("`") ? el("code", "", t.slice(1, -1)) : el("i", "", t.slice(1, -1)));
    last = m.index + t.length;
  }
  if (last < s.length) parent.appendChild(document.createTextNode(s.slice(last)));
  return parent;
}

function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function markdown(src) {
  const box = el("div", "md");
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    if (h) {
      box.appendChild(inline(el(`h${Math.min(h[1].length + 2, 6)}`), h[2]));
      i += 1;
      continue;
    }
    if (line.trim().startsWith("|") && i + 1 < lines.length && /^\s*(?:\|\s*)?:?-{2,}/.test(lines[i + 1])) {
      const wrap = el("div", "table-wrap");
      const t = el("table", "table md-table");
      const head = el("tr");
      cells(line).forEach((c) => head.appendChild(inline(el("th"), c)));
      t.appendChild(el("thead")).appendChild(head);
      const body = t.appendChild(el("tbody"));
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const tr = el("tr");
        cells(lines[i]).forEach((c) => tr.appendChild(inline(el("td"), c)));
        body.appendChild(tr);
        i += 1;
      }
      wrap.appendChild(t);
      box.appendChild(wrap);
      continue;
    }
    if (/^\s*([-*]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const ul = el(ordered ? "ol" : "ul");
      while (i < lines.length && /^\s*([-*]|\d+[.)])\s+/.test(lines[i])) {
        let item = lines[i].replace(/^\s*([-*]|\d+[.)])\s+/, "");
        i += 1;
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*]|\d+[.)])\s+/.test(lines[i])) {
          item += " " + lines[i].trim();
          i += 1;
        }
        ul.appendChild(inline(el("li"), item));
      }
      box.appendChild(ul);
      continue;
    }
    if (/^(~{3,}|`{3,})/.test(line)) {
      const fence = line.match(/^(~{3,}|`{3,})/)[1];
      const body = [];
      i += 1;
      while (i < lines.length && !lines[i].startsWith(fence)) { body.push(lines[i]); i += 1; }
      i += 1;
      box.appendChild(el("pre", "md-pre", body.join("\n")));
      continue;
    }
    const para = [line.trim()];
    i += 1;
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|\s*\||\s*([-*]|\d+[.)])\s|~{3,}|`{3,})/.test(lines[i])) {
      para.push(lines[i].trim());
      i += 1;
    }
    box.appendChild(inline(el("p"), para.join(" ")));
  }
  return box;
}

function doc(d, title) {
  const wrap = el("div", "doc");
  const head = el("div", "card-head");
  head.append(el("span", "title", title || d.name), el("span", "sub", d.name));
  wrap.appendChild(head);
  const body = el("div", "doc-body");
  body.appendChild(d.name.endsWith(".md") ? markdown(d.text) : el("pre", "script-text", d.text));
  if (d.truncated) body.appendChild(el("p", "note-text below", "[… the rest is too long to show here]"));
  wrap.appendChild(body);
  return wrap;
}

function empty(t, d) {
  const e = el("div", "empty");
  e.append(el("div", "t", t), el("div", "d", d));
  return e;
}

// ---- the list

function steps(row) {
  const box = el("div", "mini-steps");
  for (const s of row.steps || []) {
    const sq = el("span", `sq${s.done ? " done" : ""}${s.partway ? " part" : ""}`);
    sq.title = `${s.label}: ${s.done ? "done" : s.partway ? "partway" : "not yet"}`;
    box.appendChild(sq);
  }
  return box;
}

function renderList(d) {
  list = d;
  stationZone = d.timezone || undefined;
  const err = $("listError");
  err.hidden = !d.error;
  err.textContent = d.error || "";
  const body = $("epRows");
  body.replaceChildren();
  const rows = d.episodes || [];
  if (!rows.length) {
    const tr = el("tr");
    const td = el("td");
    td.colSpan = 4;
    td.appendChild(empty("No episodes yet", `No date folders in "${d.folder || "episodes"}". Make one with: `
      + `python3 -m crosstalk new YYYY-MM-DD --root <the path to "${d.folder || "episodes"}">`));
    tr.appendChild(td);
    body.appendChild(tr);
    return;
  }
  let group = null;
  for (const r of rows) {
    const g = r.group === "aired" ? "aired" : r.next ? "next" : "later";
    if (g !== group) {
      group = g;
      const tr = el("tr", "group");
      const td = el("td", "", g === "next" ? "Next to air" : g === "later" ? "After that" : "Aired · newest first");
      td.colSpan = 4;
      tr.appendChild(td);
      body.appendChild(tr);
    }
    const tr = el("tr", r.onAir ? "live" : "");
    tr.appendChild(el("td", "num", shortDate(r.episode) + (r.isToday ? " · today" : "")));
    const what = el("td");
    what.appendChild(el("div", "ep-title", r.headline || (r.group === "aired" ? "Untitled" : "Not titled yet")));
    what.appendChild(el("div", r.error ? "note-text err" : "note-text", r.error ? `${r.status}: ${r.error}` : r.status));
    tr.appendChild(what);
    const st = el("td");
    st.appendChild(steps(r));
    tr.appendChild(st);
    const open = el("td", "right");
    open.appendChild(navLink("Open", r.episode, "plan", "btn sm"));
    tr.appendChild(open);
    body.appendChild(tr);
  }
  if (d.olderHidden) {
    const tr = el("tr");
    const td = el("td", "note-text", `${d.olderHidden} older episode${d.olderHidden === 1 ? "" : "s"} not shown.`);
    td.colSpan = 4;
    tr.appendChild(td);
    body.appendChild(tr);
  }
}

async function loadList() {
  try {
    renderList(await api("/api/ui/episodes"));
  } catch (e) {
    const err = $("listError");
    err.hidden = false;
    err.textContent = `Can't read the episode folders (${e.message}).`;
  }
}

// ---- one episode

function renderTabs() {
  const nav = $("tabs");
  nav.replaceChildren();
  for (const [key, label] of TABS) {
    const a = navLink(label, view.ep, key, `tab${key === view.tab ? " on" : ""}`);
    if (key === view.tab) a.setAttribute("aria-current", "page");
    nav.appendChild(a);
  }
}

function partPicker(parts, key, onPick) {
  const bar = el("div", "seg");
  for (const n of parts) {
    const b = el("button", `seg-b${n === partPick[key] ? " on" : ""}`, `Part ${n}`);
    b.type = "button";
    b.addEventListener("click", () => {
      partPick[key] = n;
      onPick();
    });
    bar.appendChild(b);
  }
  return bar;
}

function pickOf(key, parts) {
  if (!parts.includes(partPick[key])) partPick[key] = parts[0];
  return partPick[key];
}

function kv(pairs) {
  const dl = el("dl", "kv");
  for (const [k, v] of pairs) {
    if (v == null || v === "") continue;
    dl.append(el("dt", "", k), el("dd", "", String(v)));
  }
  return dl;
}

function factList(facts) {
  const ul = el("ul", "facts");
  for (const f of facts) {
    const li = el("li");
    li.append(el("span", "chip", f.id), document.createTextNode(" " + (f.text == null ? "not in this part's plan" : f.text)));
    if (f.missing) li.classList.add("err");
    ul.appendChild(li);
  }
  return ul;
}

// ---- outlets: each fact's sources, marked against the lists (preferred, banned)

function outletsById(d) {
  const m = {};
  for (const f of (d.outlets && d.outlets.facts) || []) m[f.id] = f;
  return m;
}

function sourceBadges(f) {
  const box = el("div", "marks");
  for (const s of f.sources) {
    const kind = s.banned.length ? "danger" : s.preferred.length ? "ink" : "";
    const b = badge(s.key, kind);
    b.title = s.text + (s.banned.length ? " · banned" : s.preferred.length ? " · preferred" : "");
    box.appendChild(b);
  }
  if (!f.sources.length) box.appendChild(el("span", "note-text", "no source given"));
  return box;
}

function marksList(f) {
  const box = el("div", "marks");
  for (const m of f.marks) box.appendChild(badge(m, "danger"));
  return box;
}

const TAB = {
  plan(d, box) {
    const planParts = d.parts.map((p) => p.part);
    box.appendChild(toolbar(editButton("Edit lineup", "PLAN.md", { title: "Lineup" }),
                            editButton("New part", `plans/part${nextPart(planParts)}.json`, { title: "New part" })));
    if (d.planMd) box.appendChild(doc(d.planMd, "Lineup"));
    if (!d.parts.length) box.appendChild(empty("No plans yet", "Each part's plan goes in plans/partN.json."));
    for (const p of d.parts) {
      const card = el("div", "doc");
      const head = el("div", "card-head");
      head.append(el("span", "title", `Part ${p.part}`), el("span", "sub", `plans/part${p.part}.json`),
                  headButtons(editButton("Edit", `plans/part${p.part}.json`, { title: `Plan for part ${p.part}` }),
                              actButton("Write a draft", () => askWrite(p.part))));
      card.appendChild(head);
      const body = el("div", "doc-body");
      if (p.error) body.appendChild(el("div", "alert", p.error));
      body.appendChild(kv([["Minutes", p.minutes], ["Panel", p.panel.join(", ")]]));
      if (p.brief) body.appendChild(el("pre", "script-text brief", p.brief));
      const sides = Object.entries(p.sides);
      if (sides.length) {
        body.appendChild(el("h4", "sub-h", "Sides"));
        body.appendChild(kv(sides));
      }
      if (p.facts.length) {
        body.appendChild(el("h4", "sub-h", "Facts"));
        body.appendChild(factList(p.facts));
      }
      if (p.heard) body.appendChild(kv([["Heard", p.heard]]));
      card.appendChild(body);
      box.appendChild(card);
    }
    if (d.notes && d.notes.length) {
      const card = el("div", "doc");
      const head = el("div", "card-head");
      head.append(el("span", "title", "Notes for the producer"), el("span", "sub", "NOTES.md, from the web page"));
      card.appendChild(head);
      const feed = el("div", "feed");
      for (const n of d.notes) {
        const row = el("div", "e");
        row.append(el("span", "when", n.at.slice(5, 16).replace("T", " ")), el("span"), el("span", "what", n.text));
        feed.appendChild(row);
      }
      card.appendChild(feed);
      box.appendChild(card);
    }
  },

  facts(d, box) {
    box.appendChild(toolbar(editButton("Edit fact sheet", "FACTS.md", { title: "Fact sheet" })));
    const byId = outletsById(d);
    const oc = d.outlets || {};
    const marked = (oc.facts || []).filter((f) => f.marks.length);
    const incomplete = oc.incomplete || [];
    const sum = el("div", oc.error || oc.marked || incomplete.length ? "alert" : "alert calm");
    if (oc.error) sum.textContent = `Outlet check: ${oc.error}`;
    else {
      const shown = marked.slice(0, 40).map((f) => `${f.id} (${f.marks.join("; ")})`).join(" · ");
      sum.textContent = `Outlet check (preferred only ${oc.preferredOnly ? "on" : "off"}): `
        + (oc.marked ? `${oc.marked} of ${oc.total} facts marked: ${shown}${oc.marked > 40 ? " · …" : ""}.`
          : `nothing marked in ${oc.total} facts.`)
        + (incomplete.length ? ` Incomplete, so not a pass: ${incomplete.join("; ")}.` : "")
        + " Edit the lists on the Outlets page.";
    }
    box.appendChild(sum);
    const card = el("div", "doc");
    const head = el("div", "card-head");
    head.append(el("span", "title", "Facts in the plans"), el("span", "sub", `${d.facts.length} facts · where each is used`));
    card.appendChild(head);
    if (!d.facts.length) {
      card.appendChild(empty("No facts yet", "Facts come from each part's plan (its facts field)."));
    } else {
      const wrap = el("div", "table-wrap");
      const t = el("table", "table");
      const hr = el("tr");
      ["ID", "Fact", "Planned in", "Said in", "Outlets"].forEach((h) => hr.appendChild(el("th", "", h)));
      t.appendChild(el("thead")).appendChild(hr);
      const tb = t.appendChild(el("tbody"));
      for (const f of d.facts) {
        const tr = el("tr");
        tr.appendChild(el("td", "num", f.id));
        tr.appendChild(el("td", "", f.text));
        tr.appendChild(el("td", "num", f.plannedIn.map((n) => `part ${n}`).join(", ")));
        const said = el("td", "num", f.usedIn.length ? f.usedIn.map((n) => `part ${n}`).join(", ") : "not said");
        if (!f.usedIn.length) said.classList.add("muted");
        tr.appendChild(said);
        const o = byId[f.id];
        const oc = el("td");
        if (o) {
          oc.appendChild(sourceBadges(o));
          if (o.marks.length) oc.appendChild(marksList(o));
          if (o.marks.length) tr.classList.add("flagged");
        } else {
          const capped = (d.outlets && d.outlets.total) > ((d.outlets && d.outlets.facts) || []).length;
          oc.appendChild(el("span", "note-text", capped ? "not in the facts the page shows (too many to send)" : "not on the sheet"));
        }
        tr.appendChild(oc);
        tb.appendChild(tr);
      }
      wrap.appendChild(t);
      card.appendChild(wrap);
    }
    box.appendChild(card);
    if (d.notInPlan.length) {
      const a = el("div", "alert");
      a.textContent = "Tags in a script with no line in that part's plan: "
        + d.notInPlan.map((x) => `${x.id} (part ${x.part})`).join(", ") + ". Check them before air.";
      box.appendChild(a);
    }
    if (d.factsMd) box.appendChild(doc(d.factsMd, "Fact sheet"));
    else box.appendChild(empty("No fact sheet", "The research step's sheet goes in FACTS.md: each fact, its sources and dates."));
  },

  drafts(d, box) {
    if (!d.drafts.length) {
      box.appendChild(empty("No drafts yet", "Write one from a part's plan, on the Plan tab: crosstalk write puts each "
        + "draft in writing/partN-sSEED.txt."));
      return;
    }
    const parts = [...new Set(d.drafts.map((x) => x.part))];
    const n = pickOf("drafts", parts);
    box.appendChild(partPicker(parts, "drafts", () => drawTab()));
    box.appendChild(toolbar(actButton(`Write another draft of part ${n}`, () => askWrite(n))));
    for (const x of d.drafts.filter((y) => y.part === n)) {
      const card = el("div", "doc");
      const head = el("div", "card-head");
      head.append(el("span", "title", `Seed ${x.seed}`), el("span", "sub", `writing/${x.name}`),
                  headButtons(plainButton("Start the script from this draft", () => {
                    if (x.truncated) {
                      toast("This draft is too long to copy from the page: open it in an editor.", "err", 8000);
                      return;
                    }
                    openEditor(`script/part${x.part}.txt`, { text: x.text, title: `Script from seed ${x.seed}`,
                      note: "The draft is copied in. Edit it for the ear, check each tag against its fact, then Save." });
                  })));
      card.appendChild(head);
      const body = el("div", "doc-body");
      if (x.request) body.appendChild(kv(Object.entries(x.request)));
      body.appendChild(el("pre", "script-text", x.text));
      if (x.truncated) body.appendChild(el("p", "note-text below", "[… the rest is too long to show here]"));
      card.appendChild(body);
      box.appendChild(card);
    }
  },

  script(d, box) {
    const notesBtn = editButton("Edit notes on the edit", "EDIT-NOTES.md", { title: "What the edit changed" });
    if (!d.parts.length) {
      box.appendChild(toolbar(editButton("New script", "script/part1.txt", { title: "New script" }), notesBtn));
      box.appendChild(empty("No script yet", "The edited script for each part goes in script/partN.txt. Start one "
        + "from a draft on the Drafts tab, or write it here."));
    } else {
      const parts = d.parts.map((p) => p.part);
      const n = pickOf("script", parts);
      box.appendChild(partPicker(parts, "script", () => drawTab()));
      box.appendChild(toolbar(editButton(`Edit part ${n}`, `script/part${n}.txt`, { title: `Script, part ${n}` }),
                              actButton(`Record part ${n}`, () => askRecord(n)),
                              editButton("New script", `script/part${nextPart(parts)}.txt`, { title: "New script" }),
                              notesBtn));
      const p = d.parts.find((x) => x.part === n);
      const grid = el("div", "script-grid");
      const lines = el("div", "script-lines");
      const side = el("div", "fact-side");
      side.append(el("div", "k", "Fact"), el("p", "note-text", "Pick a tag in the script to see its line from the plan."));
      const byId = outletsById(d);
      const showFact = (id) => {
        side.replaceChildren(el("div", "k", `Fact ${id}`),
          el("p", "", p.facts[id] || "Not in this part's plan: check it before air."));
        const o = byId[id];
        side.appendChild(el("div", "k", "Sources"));
        if (d.outlets && d.outlets.error) {
          side.appendChild(el("p", "note-text err", `Can't check outlets: ${d.outlets.error}`));
          return;
        }
        if (!o) {
          const capped = d.outlets && d.outlets.total > (d.outlets.facts || []).length;
          side.appendChild(el("p", "note-text", capped ? "Not among the facts the page was sent (too many); crosstalk outlets check reads them all."
            : "Not on the fact sheet (FACTS.md) or in a plan with its sources."));
          return;
        }
        const ul = el("ul", "src-list");
        for (const s of o.sources) {
          const li = el("li");
          const kind = s.banned.length ? "danger" : s.preferred.length ? "ink" : "";
          li.append(badge(s.banned.length ? `banned · ${s.key}` : s.preferred.length ? `preferred · ${s.key}` : s.key, kind),
                    el("span", "note-text", s.text));
          ul.appendChild(li);
        }
        if (!o.sources.length) ul.appendChild(el("li", "note-text", "no source given"));
        side.appendChild(ul);
        if (o.marks.length) side.appendChild(marksList(o));
        side.appendChild(el("p", "note-text", `From ${o.from}.`));
      };
      for (const para of p.text.replace(/\r\n?/g, "\n").split(/\n\s*\n/)) {
        const t = para.trim();
        if (!t) continue;
        if (t.split("\n").every((l) => l.trimStart().startsWith("#"))) {
          lines.appendChild(el("div", "s-line comment", t));
          continue;
        }
        const m = /^([A-Z][A-Z' -]{0,30}):\s*([\s\S]*)$/.exec(t);
        const row = el("div", "s-line");
        if (m) row.appendChild(el("span", "who", m[1]));
        const said = el("span", "said");
        const body = m ? m[2] : t;
        let last = 0;
        for (const tm of body.matchAll(/\[([^\]\n]{1,60})\]/g)) {
          if (tm.index > last) said.appendChild(document.createTextNode(body.slice(last, tm.index)));
          for (const id of tm[1].split(/[,;\s]+/).filter(Boolean)) {
            const b = el("button", `chip${p.missing.includes(id) ? " err" : ""}`, id);
            b.type = "button";
            b.addEventListener("click", () => showFact(id));
            said.appendChild(b);
          }
          last = tm.index + tm[0].length;
        }
        if (last < body.length) said.appendChild(document.createTextNode(body.slice(last)));
        row.appendChild(said);
        lines.appendChild(row);
      }
      if (p.truncated) lines.appendChild(el("p", "note-text below", "[… the rest is too long to show here]"));
      grid.append(lines, side);
      box.appendChild(grid);
      if (p.missing.length) {
        const a = el("div", "alert");
        a.textContent = `Tags with no line in this part's plan: ${p.missing.join(", ")}.`;
        box.appendChild(a);
      }
    }
    if (d.editNotes) box.appendChild(doc(d.editNotes, "What the edit changed"));
  },

  review(d, box) {
    if (!d.files.length) {
      box.appendChild(empty("No second opinion yet", "Put the other model's findings, and your verdict on each, in review/."));
      return;
    }
    d.files.forEach((f) => box.appendChild(doc(f, f.name.replace(/^review\//, ""))));
  },

  audio(d, box) {
    if (!d.parts.length) {
      box.appendChild(empty("No recordings yet", "Record a part from the Script tab: crosstalk render writes each part to audio/partN/."));
      return;
    }
    for (const p of d.parts) {
      const card = el("div", "doc");
      const head = el("div", "card-head");
      head.append(el("span", "title", `Part ${p.part}`), el("span", "sub", `audio/part${p.part}/`));
      head.appendChild(headButtons(p.hasAudio ? plainButton("Listen", () => openListen(p.part, p.audioName)) : null,
                                   actButton("Record again", () => askRecord(p.part, true))));
      card.appendChild(head);
      const body = el("div", "doc-body");
      if (p.error) body.appendChild(el("div", "alert", p.error));
      const s = p.summary || {};
      body.appendChild(kv([["Length", s.duration_s != null ? length(s.duration_s) : null], ["Sentences", s.sentences],
                           ["Flagged", s.flags], ["Loudness", s.I_LUFS != null ? `${s.I_LUFS} LUFS` : null],
                           ["Peak", s.peak_dBFS != null ? `${s.peak_dBFS} dBFS` : null], ["Range", s.LRA != null ? `${s.LRA} LU` : null]]));
      if (!p.summary) body.appendChild(el("p", "note-text", "No report.json for this part."));
      if (p.flagged.length) {
        body.appendChild(el("h4", "sub-h", "Flagged by the ears"));
        const wrap = el("div", "table-wrap");
        const t = el("table", "table");
        const hr = el("tr");
        ["#", "Who", "Written", "Heard"].forEach((h) => hr.appendChild(el("th", "", h)));
        t.appendChild(el("thead")).appendChild(hr);
        const tb = t.appendChild(el("tbody"));
        for (const f of p.flagged) {
          const tr = el("tr");
          tr.append(el("td", "num", String(f.n ?? "")), el("td", "", f.who), el("td", "", f.text), el("td", "", f.heard));
          tb.appendChild(tr);
        }
        wrap.appendChild(t);
        body.appendChild(wrap);
      }
      card.appendChild(body);
      box.appendChild(card);
    }
  },

  air(d, box) {
    box.appendChild(toolbar(actButton("Check the station", () => runAction({ action: "check", episode: view.ep })),
                            actButton("Dry run", () => runAction({ action: "dryrun", episode: view.ep })),
                            actButton("Upload", () => askUpload(null), "solid"),
                            actButton("Clean up", askCleanup, "danger")));
    approvalCard(box);
    if (!d.parts) return;
    const card = el("div", "doc");
    const head = el("div", "card-head");
    head.append(el("span", "title", "Parts"), el("span", "sub", "air/ · read every 5 seconds"));
    card.appendChild(head);
    const wrap = el("div", "table-wrap");
    const t = el("table", "table");
    const hr = el("tr");
    ["#", "Length", "Planned", "Latest", "Pressed", "Heard", "State"].forEach((h) => hr.appendChild(el("th", "", h)));
    t.appendChild(el("thead")).appendChild(hr);
    const tb = t.appendChild(el("tbody"));
    for (const r of d.parts) {
      const tr = el("tr", r.state === "on air" ? "live" : "");
      [String(r.part), length(r.seconds), r.planned || "—", r.latest || "—",
       r.pressedAt ? clockOf(r.pressedAt * 1000) : "—", r.heardAt ? clockOf(r.heardAt) : "—"]
        .forEach((c) => tr.appendChild(el("td", "num", c)));
      const [label, kind] = STATE[r.state] || [r.state, ""];
      const st = el("td");
      st.appendChild(badge(label, kind, r.state === "on air" || r.state === "pressed"));
      tr.appendChild(st);
      tb.appendChild(tr);
    }
    wrap.appendChild(t);
    card.appendChild(wrap);
    const r = d.runner || {};
    card.appendChild(el("p", "note-text pad", `Runner: ${r.busy ? `${r.busy}${r.since ? ` since ${clockOf(r.since * 1000)}` : ""}` : "not running"}`
      + ` · Stop file: ${r.stop ? "present, nothing more will be pressed" : "none"}`));
    box.appendChild(card);
    const log = el("div", "doc");
    const lh = el("div", "card-head");
    lh.append(el("span", "title", "Air log"), el("span", "sub", "air/air.log, newest first"));
    log.appendChild(lh);
    if (!d.activity.length) {
      log.appendChild(empty("Nothing logged", "The runner writes here when it runs."));
    } else {
      const feed = el("div", "feed");
      for (const e of d.activity) {
        const row = el("div", "e");
        const what = [e.step, e.part != null ? `part ${e.part}` : "", e.reason, e.note, e.error].filter(Boolean).join(" · ");
        const t2 = Date.parse(e.t || "");
        row.append(el("span", "when", Number.isNaN(t2) ? "" : clockOf(t2)), el("span"), el("span", "what", what));
        feed.appendChild(row);
      }
      log.appendChild(feed);
    }
    box.appendChild(log);
  },

  sources(d, box) {
    box.appendChild(toolbar(actButton("Make the sources page", askSources)));
    const card = el("div", "doc");
    const head = el("div", "card-head");
    head.append(el("span", "title", "Sources page"), el("span", "sub", "what crosstalk sources last made"));
    card.appendChild(head);
    const body = el("div", "doc-body");
    if (d.marker) {
      body.appendChild(kv([["Stage", d.marker.stage], ["Made", d.marker.at.replace("T", " ").slice(0, 16)],
                           ["Folder", d.marker.folder]]));
      if (d.marker.stage === "before air") {
        body.appendChild(el("p", "note-text", "Made before air, with every part. Run crosstalk sources again after the show: it then keeps only what aired."));
      }
    } else {
      body.appendChild(el("p", "note-text", "Not made yet. Make it before air, so listeners can check the facts while the show plays."));
    }
    card.appendChild(body);
    box.appendChild(card);
    const used = el("div", "doc");
    const uh = el("div", "card-head");
    uh.append(el("span", "title", "Facts each part says"), el("span", "sub", "the tags in each script, with their line from the plan"));
    used.appendChild(uh);
    const ub = el("div", "doc-body");
    if (!d.parts.length) ub.appendChild(el("p", "note-text", "No scripts yet."));
    for (const p of d.parts) {
      ub.appendChild(el("h4", "sub-h", `Part ${p.part}`));
      ub.appendChild(p.facts.length ? factList(p.facts) : el("p", "note-text", "No fact tags in this script."));
    }
    used.appendChild(ub);
    box.appendChild(used);
    d.site.forEach((s) => box.appendChild(doc(s, s.name.replace(/^site\//, "In this folder: "))));
  },
};

function length(sec) {
  if (sec == null) return "—";
  const s = Math.round(sec);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function openListen(n, name, kind, sha, onPlayed) {
  const d = $("listenDialog");
  const a = $("listenAudio");
  text("listenTitle", `Part ${n} · listen · ${longDate(view.ep)}`);
  text("listenNote", kind === "upload"
    ? `Playing ${name}: the very file upload would send.`
    : `Playing ${name || "the recording"} from this machine, as the recorder made it. The station levels uploads itself.`);
  a.src = `/api/ui/part?episode=${encodeURIComponent(view.ep)}&part=${n}&kind=${kind === "upload" ? "upload" : "audio"}`
    + (sha ? `&sha256=${encodeURIComponent(sha)}` : "");
  a.onplaying = onPlayed ? () => { onPlayed(); a.onplaying = null; } : null;
  d.showModal();
  a.play().catch(() => {});
}

let tabData = null;
let tabBusy = false;       // a refresh is on its way: the next one waits rather than replace it

function drawTab() {
  const box = $("tabBody");
  box.replaceChildren();
  if (!tabData) {
    box.appendChild(el("p", "note-text pad", "Reading…"));
    return;
  }
  const err = $("tabError");
  err.hidden = !tabData.error;
  err.textContent = tabData.error || "";
  if (!TAB[view.tab]) return;
  try {
    TAB[view.tab](tabData, box);
  } catch (e) {          // a tab the server could only partly read: keep its error, say what's missing
    if (!tabData.error) {
      err.hidden = false;
      err.textContent = `Can't show this tab: ${e.message}`;
    }
  }
}

function epLede() {
  const row = list && (list.episodes || []).find((r) => r.episode === view.ep);
  const bits = [];
  if (row && row.headline) bits.push(row.headline);
  if (row) bits.push(row.status);
  return bits.join(" · ") || "";
}

async function loadTab(quiet) {
  if (quiet && tabBusy) return;
  const mine = ++ask;
  const { ep, tab } = view;
  tabBusy = true;
  if (!quiet) {
    tabData = null;
    forgetApproval();
    drawTab();
  }
  try {
    const d = await api(`/api/ui/episode?episode=${encodeURIComponent(ep)}&tab=${encodeURIComponent(tab)}`);
    if (mine !== ask) return;
    if (d.timezone) stationZone = d.timezone;
    tabData = d;
    drawTab();
  } catch (e) {
    if (mine !== ask) return;
    const err = $("tabError");
    err.hidden = false;
    err.textContent = e.message === "not found" ? `There's no episode folder for ${ep}.` : `Can't read this tab (${e.message}).`;
    if (!quiet) $("tabBody").replaceChildren();
  } finally {
    if (mine === ask) tabBusy = false;
  }
}

// ---- drawing the view, and keeping it fresh

function render() {
  const onEp = !!view.ep;
  ["listHead", "listCard"].forEach((n) => { $(n).hidden = onEp; });
  ["epHead", "epCard"].forEach((n) => { $(n).hidden = !onEp; });
  $("listError").hidden = true;
  $("tabError").hidden = true;
  $("crumbSep").hidden = $("crumbEp").hidden = !onEp;
  if (onEp) {
    text("crumbEp", shortDate(view.ep));
    text("epTitle", `${showName}, ${longDate(view.ep)}`);
    text("epLede", epLede());
    document.title = `${shortDate(view.ep)} · Episodes · ${showName}`;
    renderTabs();
    loadTab(false);
    if (!list) loadList().then(() => text("epLede", epLede()));
  } else {
    document.title = `Episodes · ${showName}`;
    loadList();
  }
  schedule();
}

function schedule() {
  clearInterval(timer);
  clearInterval(stationTimer);
  timer = stationTimer = null;
  if (document.visibilityState !== "visible") return;
  stationTimer = setInterval(readStation, 5000);
  if (!view.ep) timer = setInterval(loadList, 10000);
  else if (view.tab === "air") timer = setInterval(() => loadTab(true), 5000);
}

async function start() {
  const s = await startShell();
  if (s.show) showName = s.show;
  act("listenClose").addEventListener("click", () => $("listenDialog").close());
  act("newEpisode").addEventListener("click", async () => {
    if (!list) await loadList();
    askNewEpisode(((list && list.episodes) || []).map((r) => r.episode));
  });
  startActions((fin) => {        // an action ended, or a file was saved: read the folder again
    forgetApproval();
    if (fin && fin.action === "new" && fin.code === 0 && fin.episode) {
      list = null;
      go(fin.episode, "plan");
      return;
    }
    if (view.ep) {
      loadTab(true);
      loadList().then(() => text("epLede", epLede()));
    } else {
      loadList();
    }
  });
  $("listenDialog").addEventListener("close", () => {
    const a = $("listenAudio");
    a.pause();
    a.removeAttribute("src");
    a.load();
  });
  $("crumbList").addEventListener("click", (e) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    go(null);
  });
  window.addEventListener("popstate", () => { readLocation(); render(); });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") readStation();
    schedule();
  });
  readLocation();
  readStation();
  render();
}

start().catch((e) => toast(`Can't start the page: ${e.message}`, "err", 8000));
