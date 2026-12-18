# Security

## Reporting a problem

Please don't open a public issue for a security problem. Use GitHub's private reporting instead: open the
repository's Security tab and choose "Report a vulnerability".

Tell us what you found, how to reproduce it, and what it would let someone do: play audio on a station, read or
change its settings, see a token, or anything else. If you can, say which version (commit) you tested.

We're a small station, not a company. We'll reply in the report as soon as we can, agree a fix with you, and credit
you in the fix unless you'd rather we didn't.

## What counts

Anything in this repository that could let someone:

- put audio on air, or keep it off, without the operator meaning to;
- read, leak or misuse a Subwave login or token;
- change station settings through the kit;
- run code on the machine that runs the kit.

Problems in Subwave itself belong with [Subwave](https://github.com/perminder-klair/subwave). If you're not sure
which side a problem is on, report it here and we'll pass it along.

## How the kit is meant to run

See "Security" in the [README](README.md#security): what we assume about the machine and network, what we recommend,
and the risks the kit can't remove.
