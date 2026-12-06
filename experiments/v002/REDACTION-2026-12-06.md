# Redaction of 2026-12-06

The owner decided to remove private project names from the public v002 record. Only
wording changed. No measurement, threshold, case, label or model output changed.

What changed:

- `EVALUATION_PROTOCOL.md`: two private project names were replaced with neutral
  descriptions ("a separate prerequisite planner", "other tools", "other projects").
- `REPORT.md`, `build_evidence_demo.py` and `index.html`: the same planner name was
  replaced in the further-test recommendation.

Hash chain: the protocol is one of the frozen implementation assets, so
`evidence/campaign/v002-frozen/freeze.json` records its new hash. The new freeze and
threshold hashes were then carried through `thresholds.json`, both `report.json` phase
locks, `evidence.json`, `MANIFEST.json` and `EXPORT-MANIFEST.json`. Before this change,
these files held the hashes of the unredacted text.

Check: `python -B experiments/v002/reproduce.py` reports `verified`. The
`--hashes-only` run and the `tests` and `study-execution` suites pass.

Not changed: `release/` is frozen and still quotes one private name in
`CLAUDE-REVIEW.md`, and `PUBLIC-EXPORT.json` records the original export.
