# Contributing

Show us a problem we can reproduce and the behavior you want to change. Include
the commit, a small synthetic case, the command you ran, and the result. Keep
the change small enough to review.

For routing changes, show both the model's recommendation and the action that
passed the evidence checks. For cost claims, count routing, retries, and rejected
recommendations. If a measurement is missing, say so.

The v002 study is frozen; `python check.py` verifies its recorded hashes. Put new
behavior in a new version with fresh cases.
Passing a synthetic test doesn't establish a live-model result.

Run the affected offline tests. The basic README commands make no provider calls.
Don't add automatic model downloads, package installs, or live tests to that path.
This repo grants no spending allowance. A live run needs explicit authorization
and a budget record.

Before every public update, follow the [privacy checklist](https://github.com/rustybladerunner/jev-skills/blob/main/PUBLICATION.md).
`python check.py` enforces the mechanical part. Review by hand what it can't see:
release archives, reachable history, private source material, hardware
identifiers and raw agent conversations. Use synthetic examples, and record what
was checked and any limits.

AI assistance is welcome. Say what ran, what was reviewed, and what remains
untested. A model's approval is one review, not proof of safety. Use the
[writing guide](https://github.com/rustybladerunner/jev-skills/blob/main/STYLE.md)
for clear explanations that keep those distinctions intact.

Our code and documentation use the MIT license. Keep third-party licenses and
attribution. This release doesn't include third-party model weights, a tokenizer
environment, or the Calyx implementation.
