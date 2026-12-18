# Edit notes: example episode, part 1

`writing/part1-s11.txt` is a real, unedited draft from `crosstalk write` (Qwen3.6-35B-A3B, seed 11,
on `plans/part1.json`). `script/part1.txt` is the edit that would be recorded. The draft is a fair
sample: good bones, and every kind of fault the edit step exists to catch.

| In the draft | Kind | What the edit did |
|---|---|---|
| Wes: "look at what happened last time ... In nineteen seventy four ... If we keep daylight saving time permanent now, we avoid those dark winter mornings entirely" | **fact turned upside down** | The 1974 trial *was* permanent daylight time, and the dark mornings are the case against it [D-4]. The fact moved to Bea, whose side it supports. Wes answers it with an opinion instead. |
| Wes: "no light at all from nine to three in December" | **invented** | Not in the facts. Cut. (A sentence with a number in it and no tag is the first thing to look for.) |
| Bea: Hawaii and Arizona don't change "because they know the cost"; "In places like Arizona, standard time aligns with the sun for morning routines" | **invented reasons** | The fact says only that they don't observe it [D-2]. Kept the fact, moved it to Harriet's setup, dropped the reason. |
| Bea: "The Senate even tried to pass a law to keep daylight saving time forever" | **half a fact** | The fact says the House never voted and it didn't become law [D-3]. Harriet says the whole thing in the setup. |
| Bea: "I will concede that waking up to darkness is cruel" | **side given away** | A concession of the other side's case, which is hers. Cut. |
| "Good noon"; "We will hear more on this debate next hour" | **invented format** | The plan says music next, nothing about another hour. |
| Harriet hands off "what we actually do right now" and Wes gives the facts | **anchor job missed** | The brief asks Harriet to set up in plain words. She does now, then hands off. |
| Bea: "Because the countries can't agree which time to keep" (the edit's own first try) | **tag stretched** | The fact says they haven't agreed on *how*. Caught on the tag check; now says that and the rest is labelled as her view. |
| "I am", "it is", "Let us", "do not" throughout | **house rule** | Contractions, as the house rules ask. Models drift back to full forms; the edit puts them back. |
| "evidence based policy", "agricultural past", "commerce and community" | **talking points, not people** | Cut. A retired science teacher and a hardware-store owner say things in their own words. |
| 694 words, the last three turns repeating each other | **runs past the point** | About 420 words. When both sides have made their case, Harriet wraps. |

Every fact tag in the edit was checked against its line in the plan. Then the script and the facts go to a
second model with one question: what here is wrong, unsupported or unfair? Its answers are leads to check,
not corrections to apply (see `docs/PLAYBOOK.md`).

## After the second opinion

The edit then went to a second model. Eight of its twelve findings were kept and four rejected; the verdicts and
the review itself are in `review/second-opinion.md`. The script in `script/part1.txt` includes those fixes, and the
recording report (`audio/part1/report.json`) and the sources output (`site/`) were made from it, with Kokoro voices.

