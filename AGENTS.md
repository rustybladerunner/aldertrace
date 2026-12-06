# Aldertrace public checkout

Read README.md and CONTRIBUTING.md, including the linked writing guide.
Use that guide for new prose; keep commands, measurements, and restrictions exact.
Preserve frozen datasets and implementation.
Run affected offline checks. No model calls, installs or publication by default.
Use the supplied skills/context map; no private domain memory is bundled.

Before every public push or release, follow the public-content review linked in
CONTRIBUTING.md. `python check.py` scans files and commit emails; review by hand the artifacts,
newly reachable history and personal data it can't see, and resolve findings
before upload. A clean scan is not sufficient. Report the checked scope and retain
experimental-status and evidence limitations. Never publish raw private receipts.
