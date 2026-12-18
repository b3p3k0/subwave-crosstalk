# The playbook: how a segment gets made

We got the facts right on our first reported special, but it sounded stiff on air. After that special and a
few weeks of doing a daily round table, we settled on the way we make the show now. The kit takes care of
recording and getting it on air. How good it sounds depends on the work we do around that.

Change the routine to suit your station. Keep the principles.

## Principles

Every fact that goes on air has to be on the fact sheet. To get on the sheet it needs a source.

Before we air a fact, we look for two independent sources. The primary document (the filing, the release,
the study, the text itself) counts as one, and an outlet that read it or did first-hand reporting can
supply the other. A syndicated story still counts as one source however many places you find it. A
rewrite "according to Reuters" adds nothing to the count, and a party reporting its own case through its
own outlet counts as one source.

If you have only one source, give it one more search. Then either drop the fact or say on air that you
couldn't confirm it ("according to one report, which we couldn't confirm by air time").

For national and world news, look for at least one source outside your own country. Look in the country
involved, too. If you come up empty, make a note that you looked.

The writer model gets the facts and each host's character note. Keep your own views out of the brief.
As editor you can fix the flow and correct factual errors, but you can't add facts or opinions.

In a debate, give each guest a side to argue as their own. Each should make the strongest case they can
for it, even when they get to the part that's hardest to defend. The anchor stays out of the argument.

A colleague or a listener can spot something you missed. So can a second model. Whatever the lead, check
it against the source before you change anything.

If a story involves a company whose tools you use at the station, say so on air and in the notes. Name
every company in the story whose tools you use, even if only one made the headline.

Listen to the recording as you edit. "If you only edit the script, you've edited the wrong thing."
(NPR Training)

When you test the show, run it through the same path it'll take at air time.

## Roles

You or your agent produce the show. The producer picks the lineup, does the research and puts together
the fact sheet and plans. The producer also edits the drafts, records the show and gets it on air.
Writing the hosts' opinions is outside the job.

`crosstalk write` uses your model to draft each part. The writer never sees the full text of the other
parts. As editor, the producer can cut and rearrange the copy, merge sentences and write transitions.
The ear rules below apply throughout the edit. Leave the facts and opinions as they stand.

For a second opinion we use a different model, ideally another vendor's. It reports what it finds wrong
with the accuracy or balance of the script and how it sounds to a listener. It doesn't write or edit copy.

A person listens to the recording for the final check.

## Steps

Keep notes as you go. They become the episode's list of sources, wherever you publish your show notes. Each step has a "done when" so you
know when to move on.

1. Pick the stories and decide how to divide up the show. Give each part a job (headlines, a debate,
   a report, the closer) and work out how long it'll run. Allow about 150 spoken words a minute.

2. As you research, put one fact on each line of the sheet. Give it an ID and record the outlet and
   publication date. When the source gives a date for the event, record that separately. In "told CBS on
   Saturday", Saturday can be the day CBS published the story even if the interview took place earlier.
   Keep the details exact and mark anything that might change before air. Every fact needs an ID and a
   source before you move on.

3. Choose a structure from the menu below for each part and write its driving question in one sentence.
   Give the part only the facts it needs, about a dozen at most. Give a model twenty and it'll recite
   all twenty. Save one plan per part (`plans/partN.json`).

4. Count the independent sources for every fact you've used in the plans. Decide which facts to keep,
   which to drop and which need fixing. If you're going to use a single-source fact, mark it and write
   out the words you'll use on air. Check that you haven't left any single-source facts unmarked.

5. Run `crosstalk write` with two or three seeds to get drafts for every part. Turn thinking off.
   A reasoning model can spend its whole budget thinking and never write a word.

6. Edit the drafts for the ear. You can cut or move things around, merge or split sentences and write
   transitions. Move a credit at the end of a sentence up front. If you can sharpen a host's line and
   keep the meaning, go ahead. Don't write a host's line from scratch, change the side they're arguing
   or introduce a new fact or opinion.

   Check every untagged sentence. It's either an opinion or something the writer made up. In our trials
   the tagged sentences stayed close to the facts. Nearly every invention turned up in an untagged line
   the writer put in to connect one thought to the next. There's a worked example in
   `examples/episode/EDIT-NOTES.md`.

7. Check every factual sentence against the fact it names in its tag. Check quotes word for word.
   Read the time references with the air date in mind ("Sunday" on a Sunday show means today).
   By the end of this pass every factual sentence should have a tag.

8. Send the facts and the script to another model for a second opinion. We use the prompt below.
   Check each finding against the source and write down whether you accepted or rejected it and why.
   Do that for every finding.

9. Record the show with `crosstalk render`. Listen to every flagged line until you can account for
   every flag.

10. A few hours before air, check the facts you marked as likely to change. Check again just before
    air. If anything has changed, fix the line and record the part again. You'll need to upload it
    again too.

11. Run `crosstalk air upload`, then use the runner to put the show on air (see the README).

12. After air, publish the transcript and the sources. Say what you used each source for and point out
    any fact you had only one source for.

13. Follow the corrections procedure below.

## Structure menu (after NPR Training)

A driving question works for most stories and fits with any of the structures below. Pick one question
the listener wants answered and let each part of the story answer some of it.

- For a decision with consequences, the classic news feature follows the problem through the proposed
  solution. What complicates it? What happens next?
- When you want listeners to hear what's at stake for someone, open on a real person. Bring in an expert
  to go over the record, then come back to the person you started with.
- If the sides in a dispute are clear, take it camp by camp. Let listeners hear each side's case before
  you get to where the two collide.
- For a scheduled event or a ruling, start with what was at stake beforehand. Tell listeners what
  happened and what's changed since.
- An odd story or a bit of local colour can work as a detective story. Ask why this odd thing is
  happening, then take listeners inside and explain it.

On a long show, let listeners know where they are in the story as you go. Some will have tuned in late,
so introduce people again. You can do that without repeating the facts.

## Ear rules

`crosstalk write` includes these rules in every request. We go over them again in the edit.

Give the listener a reason to be interested before you get into the details. If you're trying to fit
who, what, when and where into the opening breath, spread them out. As the story unfolds, let listeners
know where you've got to and why they'll want to stay for what's coming up.

Stick to one idea per sentence. Keep the subject close to its verb and leave out tucked-in clauses.
Would the host say it that way? If they wouldn't, rewrite it.

Say who's speaking before you read the quote. By the time you get to the end of it, the listener should
already know whose words they've been hearing.

Go easy on the numbers. Round them where you honestly can and do the maths for the listener. Write out
numbers, dates and units in words. Space out acronyms for the voice ("E P A").

Use a phrase or an image once. Allow at most one personal story per part.

Keep anything you don't want said aloud out of the script. Even a pacing note in a prompt can get read
on air. Our hosts once announced when the vocals would start.

## Attribution

Name the source out loud when you're quoting someone or giving expert advice. Do the same for a disputed
claim or a contested number. Everything else goes in the episode's list of sources.

At the top or the close of the show, include a line like this.

"Today's show draws on reporting from [outlets, big and small] and on public records from [agencies],
among others. Every source is listed [where your listeners can find them: your website, the show notes, a post]."

If you name a web address, listen to how the voice reads it. You may need to spell it for the voice (see
`docs/REFERENCE.md`, respelling).

## The second opinion

Give the reviewer read-only access to the facts and the script. Leave out anything about your station or
systems. Here's the prompt we use.

> You are a peer reviewer at a small radio station. Below are a fact sheet with IDs and a radio script whose
> factual sentences carry those IDs in brackets. Do NOT rewrite the script. Report findings only:
> A) ACCURACY: any sentence that says more than, less than, or something other than its tagged fact; any
> factual claim with no tag; any quote not word for word. Quote the sentence and cite the fact ID.
> B) BALANCE: is either side argued weaker than its best version? Is the anchor taking a side?
> C) LISTENABILITY: the top five problems for a listener hearing it once.
> Be specific and terse.

We've had real catches from this prompt, along with fair points that didn't apply to the story.
Sometimes the reviewer is confidently wrong. You have to go back to the source to tell which is which.

## What we learned about writer models

We spent a few weeks using a mid-size open model (Qwen3.6-35B-A3B) as our writer. It writes well and
can argue a side, though we had to put an instruction in the prompt to stop debate guests giving up
their side halfway through. We also had to cap a guest's catchphrase at once a show. Put one in the
character note and it'll turn up in every turn.

The model loses track of which outlet said what often enough that we need the fact tags to check its
work. It'll also use every fact you give it, which is why we keep the fact list for each part short.

We had poor luck asking it to fix a draft. It mostly copied the draft we gave it. We get a fresh draft
by going back to the facts. Earlier parts of the show cause much the same trouble because the model
takes them as a template. Give it a summary of what listeners have heard and leave out the text.

Whatever we put in the rules, it drifts back to "it is" and "do not". We put the contractions back
when we edit.

## Corrections

Follow ordinary newsroom practice. Fix an error quickly and say plainly what went wrong in the same
place the error ran. Never make a quiet edit.

| Kind | When | What to do |
|---|---|---|
| Correction | A fact that aired was wrong. | Say so at the top of the next show, before the headlines. Put a dated note wherever the episode's notes are published. |
| Clarification | Every fact was right, but the wording misled listeners. | Follow the same procedure as for a correction. |
| Update | The story was right when it aired and has since moved on. | Add it to the episode's notes. Mention it on air only if the next show covers the story. |
| Retraction | The item should never have run. | Follow the correction procedure as early as possible. Decide whether the audio stays up. |

When someone reports an error, check it under the same two-source rule you use for any other fact.
If you can't settle it, say so. The anchor reads the correction plainly and moves on without banter
or excuses.

> A correction. On Thursday we said the vote was two hundred twelve to two hundred sixteen. That was wrong: it
> was two hundred sixteen to two hundred twelve. We're sorry for the error.

Keep the audio as it aired so the archive preserves what listeners heard. Put the note above the
recording and leave the original in place.