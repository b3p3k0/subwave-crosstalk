# Testing

Three kinds of test, from cheapest to most real.

## 1. Unit tests

```bash
python3 -m pytest tests/
```

Install pytest first (`sudo apt install python3-pytest`, or `pip install pytest`). The tests run the air runner
against a fake Subwave station in the same process, checking that:

- each part plays once and in order;
- a STOP file, the wrong show on air or a schedule override means nothing is pressed;
- a second run of the same episode refuses, and so does an episode uploaded for another date;
- a part someone already queued by hand isn't pressed again;
- uploads refuse while jingle rotation may be on (ratio above 0, fractional, or missing);
- cleanup copes with a part already removed by hand;
- upload is refused while a run holds the episode, and a dry run neither waits nor takes the lock;
- no token reaches the output or the log, even when the server echoes one back in an error.

## 2. A clean install, followed literally

Before a release, a tester (a person or an agent) installs Subwave on a fresh virtual machine and follows the
README word for word. Anything that doesn't work as written counts as a failure of the instructions, is
written down, and is worked around only far enough to test the next step.

### First run, 18 December 2026

| | |
|---|---|
| Machine | a VirtualBox VM: 4 vCPU, 8 GB RAM, 40 GB disk, Ubuntu 26.04.1 LTS server |
| Station | Subwave 1.37.0 from its quick start; the built-in demo library; the station's own Kokoro voices |
| Writer and ears | Qwen3.6-35B-A3B and Whisper large-v3 on the host machine |
| Kit | commit 673aab0 |

**Result:** 42 steps. 15 passed, 16 passed after working around an earlier failure, 8 were failures of the
instructions, 2 were kit bugs, and 1 wasn't scored (the clone: the repository was private).

**The live air test passed.** A two-part show, started by the README's own cron line, aired on the VM's station
with each part exactly once and in order. The tester recorded the stream and transcribed it: speech appears in
those two places only. A second run of the same episode, and a second upload, were both refused. In a separate
run, `air stop` one second into part 1 meant part 2 was never pressed.

**Fixed after this run:**

| Found | Fixed |
|---|---|
| Station setup never said to put the show on the schedule; the first show stopped at part 1 ("the show on air is None") | Station setup now says to schedule it at the parts' hour |
| No step made the episode folder; `write` failed as written | `crosstalk new DATE` makes it |
| The config asked for show and persona ids before setup made them, and nothing listed them | `crosstalk air ids` lists them; the README says when to fill them in |
| "Tick `admin`" gave an admin + read + air token, because the pairing card starts with read and air ticked | the README and AGENTS say to untick them |
| `pip install numpy` fails on a stock Ubuntu (no pip, then PEP 668) | the README leads with the distribution's packages |
| The writer copied the prompt's example fact ID format (`[F2-1]`) instead of the plan's own IDs | the prompt's example now uses the plan's own first IDs |
| A missing file or a writer timeout ended in a Python traceback | one-line errors |
| pytest wasn't mentioned | it is |
| This page didn't exist | it does |
| AGENTS.md and the README disagreed about whether the runner had aired a show | they agree |

Also learned: a deterministic voice engine (Kokoro) returns the same audio for every take, so extra takes can't
help. The recorder now stops taking when a take repeats the last one byte for byte.

## 3. On air

We run the kit on our own station: the editorial method, the writer and the recorder make our weekday show, and
the air runner has played parts on our live station.
