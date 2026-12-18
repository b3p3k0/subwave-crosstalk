# The playbook: how a segment gets made

The kit records and airs. This is the part that decides whether the show is any good. It's the method we
settled on after our first reported special aired accurate and stilted, and after a few weeks of a daily
round table. Change it to suit your station; keep the principles.

## Principles

- **Facts first.** Nothing airs that isn't on the fact sheet, and nothing goes on the fact sheet without a source.
- **Two independent sources.** Every fact that airs has two independent sources, or the primary document (the
  filing, the release, the study, the text itself) plus one outlet that read it or reported it first-hand.
  Copies don't count twice: a syndicated story, a rewrite "according to Reuters", or a party's own outlet
  reporting its own case is one source. A fact with one source gets one more search; then it's dropped, or
  said on air as single-source ("according to one report, which we couldn't confirm by air time").
- **Look from outside too.** For national and world news, look for at least one source from outside your own
  country, and from the country involved. If you can't find one, note that you looked.
- **The hosts' words.** The writer model writes from each host's character note and the facts. Editors fix flow
  and facts; they don't add facts or opinions. Keep the producer's own views out of the brief.
- **Sides argued fairly.** In a debate, each guest is handed a side and argues it as their own, including its
  hardest part. The anchor doesn't take sides. Give the strongest version of each side, not a straw man.
- **Leads to check, not corrections to apply.** Every outside review (a second model, a colleague, a listener)
  produces leads. Each is checked against the source before anything changes.
- **Show the whole hand.** When a story involves a company whose tools your station uses, say so on air and in
  the notes, naming every such company, not only the one in the headline.
- **Edit with the ears.** "If you only edit the script, you've edited the wrong thing." (NPR Training)
- **Test the path that runs at air time,** not a neighbouring one.

## Roles

| Role | Who | Does | Never |
|---|---|---|---|
| Producer | you, or your agent | lineup, research, fact sheet, plans, edit, record, air | write the hosts' opinions |
| Writer | `crosstalk write` with your model | drafts each part | see other parts' full text |
| Editor | the producer | cut, reorder, merge, transitions, ear rules | add facts or opinions |
| Second opinion | a different model, ideally another vendor's | findings only: accuracy, balance, listenability | write or edit copy |
| Final ear | a person | listens to the recording | |

## Steps

Each step has a "done when". Keep notes per episode; they become the sources page.

1. **Lineup and length.** Pick the stories and the parts. Budget about 150 spoken words a minute. Done when: each
   part has a job (headlines, a debate, a report, the closer) and a length.
2. **Research.** One fact per line, with an ID, the outlet, the **publication date, and the event date** when the
   source gives one ("told CBS on Saturday" can be CBS's publish date, not the interview's). Keep exact details.
   Mark anything that may change before air. Done when: every fact has an ID and a source.
3. **Plan each part.** Choose a structure from the menu below. Write the driving question in one sentence. Give
   each part only its own facts, **about a dozen at most**: given twenty, a model recites them all. Done when:
   one plan per part (`plans/partN.json`).
4. **Sourcing check.** Count the independent sources for every fact the plans use. Verdict per fact: keep,
   say as single-source (with the words), drop, or fix. Done when: no single-source fact is left unmarked.
5. **Draft.** `crosstalk write`, two or three seeds. Thinking off: a reasoning model can spend its whole budget
   thinking and write nothing. Done when: every part has drafts.
6. **Edit.** Allowed: cut, reorder, merge or split sentences, write transitions, apply the ear rules, move a
   trailing credit to the front, and sharpen a host's line when the new words keep their meaning. Not allowed:
   new facts, new opinions, a changed side, or a host's line written from nothing. **Check every untagged
   sentence**: it's either an opinion or an invention. In our trials, tagged sentences stayed close to their
   facts, and nearly every invention sat in an untagged connecting line. `examples/episode/EDIT-NOTES.md` is a
   worked example.
7. **Fact check.** Every factual sentence against its tagged fact; quotes word for word; time words right for the
   air date ("Sunday" on a Sunday show means today). Done when: no untagged factual sentence.
8. **Second opinion.** The facts and the script to another model (prompt below). Check each finding against the
   source; keep or reject it, and write down why. Done when: every finding has a verdict.
9. **Record.** `crosstalk render`. Listen to every flagged line. Done when: no unexplained flag.
10. **Re-check before air.** Look at the moving facts a few hours before air and again just before. If one moved,
    fix the line, record the part again, and upload again.
11. **Air.** `crosstalk air upload`, then the runner (see the README).
12. **After air.** Publish the transcript and the sources: what each source was used for, and any single-source fact.
13. **Corrections.** See below.

## Structure menu (after NPR Training)

| Structure | Shape | Fits |
|---|---|---|
| Driving question | one question the listener wants answered; each part answers some of it | most stories; pairs with any below |
| Problem, solution, complication, future | the classic news feature | a decision with consequences |
| Person, expert, back to the person | open on a real person, step out to the record, return | human stakes |
| Camp by camp | one side, the other side, the collision | a dispute with clear sides |
| Before, event, after | what's at stake, what happened, what changed | scheduled events, rulings |
| Detective | why is this odd thing happening; go inside; explain | odd or local-colour stories |

Long shows: signpost, and **re-introduce people** for listeners who join late. Re-introducing a person is
good; repeating a fact is not.

## Ear rules

`crosstalk write` puts these in every request. The edit enforces them.

- One idea per sentence. Subject close to its verb. No tucked-in clauses.
- Say who's speaking before a quote, never after.
- Few numbers; never make the listener do maths. Round where honest.
- Hook, then unfold. Don't open with who, what, when and where in one breath.
- If the host wouldn't say it that way, don't write it that way.
- Signpost: where we are, where we're going, why keep listening.
- No phrase or image twice; at most one personal story per part.
- Numbers, dates and units in words; acronyms spaced for the voice ("E P A").
- Nothing in the script that isn't meant to be said. A pacing note in a prompt is a line waiting to be read
  aloud: our hosts once announced when the vocals would start.

## Attribution

- Name a source out loud only for a quote, a disputed claim, expert advice or a contested number.
- Everything else goes on the sources page.
- A source line at the top or the close of the show: "Today's show draws on reporting from [outlets, big and
  small] and on public records from [agencies], among others. Every source is listed on our website: [address,
  spelled the way the voice says it]." Listen to how the voice says your web address; spell it for the voice if
  you need to (see `docs/REFERENCE.md`, respelling).

## The second opinion

Give it the facts and the script only, never anything about your station or systems. Read-only. Our prompt:

> You are a peer reviewer at a small radio station. Below are a fact sheet with IDs and a radio script whose
> factual sentences carry those IDs in brackets. Do NOT rewrite the script. Report findings only:
> A) ACCURACY: any sentence that says more than, less than, or something other than its tagged fact; any
> factual claim with no tag; any quote not word for word. Quote the sentence and cite the fact ID.
> B) BALANCE: is either side argued weaker than its best version? Is the anchor taking a side?
> C) LISTENABILITY: the top five problems for a listener hearing it once.
> Be specific and terse.

Expect a mix of real catches, fair points that don't apply, and confident mistakes. That's why every finding
is checked rather than applied.

## What we learned about writer models

From a few weeks of running a mid-size open model (Qwen3.6-35B-A3B) as the writer:

- It writes well and holds a side. It can't reliably track which outlet said what; the fact tags make the audit possible.
- It revises poorly: asked to fix a draft, it copies the draft forward. Write a new draft from the facts instead.
- Given earlier text, it treats it as a template. Give it a summary of what listeners heard, never the text.
- Given every fact, it uses every fact. Give it fewer.
- It drifts back to "it is" and "do not" whatever the rules say. The edit puts the contractions back.
- Its debate guests give up their side halfway through unless the prompt says not to (it does now).
- A guest's catchphrase from the character note will appear in every turn unless capped (the prompt caps it at once a show).

## Corrections

Ordinary newsroom practice: fix it fast, say it plainly, in the same place the error ran, and never edit quietly.

| Kind | When | What to do |
|---|---|---|
| Correction | a fact that aired was wrong | say so at the top of the next show, before the headlines; a dated note on the episode's page |
| Clarification | every fact was right, but the way it was put misled | the same |
| Update | it was right when it aired; the story moved on | on the web page; on air only if the next show covers the story |
| Retraction | the item should never have run | the same as a correction, as early as possible; decide whether the audio stays up |

Check a reported error with the same two-source rule as any fact. If you can't settle it, say that. On air,
the anchor reads it plainly and moves on: no banter, no excuses.

> A correction. On Thursday we said the vote was two hundred twelve to two hundred sixteen. That was wrong: it
> was two hundred sixteen to two hundred twelve. We're sorry for the error.

Keep the aired audio and add the note above it, rather than swapping in a fixed copy. The archive is the record.
