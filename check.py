"""Run the checks the README "Start here" section tells a stranger to run.

Usage: python check.py

Prints one PASS/FAIL line per command with its duration and exits 1 if any
command fails. tests/test_check.py keeps COMMANDS identical to the README.
After the commands it runs the static rules below (tests/test_rules.py seeds
a violation for each). Findings name file and line, never the matched text.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent

COMMANDS: tuple[str, ...] = (
    "python -B skills/examples/demo.py",
    "python -B -m unittest discover -s skills/examples -v",
    "python -B experiments/v002/reproduce.py --hashes-only",
    "python -B -m unittest discover -s tests",
)


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int

    def __str__(self) -> str:
        return f"{self.path}:{self.line}  {self.rule}"


# Built from parts so this file does not match its own patterns.
HOME_PATH = re.compile(r"(/ho" r"me/[A-Za-z]|/Us" r"ers/[A-Za-z]|[A-Za-z]:\\Us" r"ers\\)")
CREDENTIAL = re.compile(
    r"\b(sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,})"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY"
)
EMAIL = re.compile(r"\b[A-Za-z0-9][\w.+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
NOREPLY = "@users.noreply.github.com"
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], stdout=subprocess.PIPE, text=True, check=True
    ).stdout


def text_lines(root: Path) -> list[tuple[str, int, str]]:
    """(path, line number, line) for every tracked text file."""
    out: list[tuple[str, int, str]] = []
    for name in git(root, "ls-files").splitlines():
        try:
            text = (root / name).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        out.extend((name, n, line) for n, line in enumerate(text.splitlines(), 1))
    return out


def load_denylist(path: str | None) -> list[str]:
    if not path or not Path(path).is_file():
        return []
    lines = (ln.split("#", 1)[0].strip() for ln in Path(path).read_text(encoding="utf-8").splitlines())
    return [ln for ln in lines if ln]


def check_privacy(root: Path, denylist: list[str]) -> list[Finding]:
    """Replaces CONTRIBUTING's "never include credentials ... machine paths" and
    AGENTS's secrets/personal-data scan for tracked files."""
    banned = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(map(re.escape, denylist)), re.I) if denylist else None
    found: list[Finding] = []
    for path, n, line in text_lines(root):
        if HOME_PATH.search(line):
            found.append(Finding("machine path", path, n))
        if CREDENTIAL.search(line):
            found.append(Finding("credential shape", path, n))
        if any(not m.group(0).endswith(NOREPLY) for m in EMAIL.finditer(line)):
            found.append(Finding("non-noreply email", path, n))
        if banned and banned.search(line):
            found.append(Finding("denylisted term", path, n))
    return found


def check_commit_emails(root: Path) -> list[Finding]:
    """Replaces the "commit metadata" half of the public-update review."""
    out = git(root, "log", "--format=%H %ae %ce")
    return [
        Finding("commit email is not GitHub noreply", sha[:12], 0)
        for sha, *emails in (ln.split() for ln in out.splitlines())
        if not all(e.endswith(NOREPLY) for e in emails)
    ]


def check_links(root: Path) -> list[Finding]:
    """Replaces "linked from" prose: relative Markdown links must resolve."""
    found: list[Finding] = []
    for path, n, line in text_lines(root):
        if not path.endswith(".md") or path.startswith("release/"):
            continue  # release/ is a frozen snapshot whose links resolve in its own archive
        for target in MD_LINK.findall(line):
            if re.match(r"[a-z][a-z0-9+.-]*:|#", target):
                continue
            if not (root / path).parent.joinpath(target.split("#")[0]).exists():
                found.append(Finding("broken relative link", path, n))
    return found


def static_findings(root: Path, denylist: list[str]) -> list[Finding]:
    return check_privacy(root, denylist) + check_commit_emails(root) + check_links(root)


def run(command: str) -> tuple[bool, float, str]:
    """Run one README command with this interpreter; return (ok, seconds, output)."""
    argv = [sys.executable, *shlex.split(command)[1:]]
    start = time.monotonic()
    proc = subprocess.run(
        argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    return proc.returncode == 0, time.monotonic() - start, proc.stdout


def main() -> int:
    failed = 0
    for command in COMMANDS:
        ok, seconds, output = run(command)
        print(f"{'PASS' if ok else 'FAIL'} {seconds:6.2f}s  {command}", flush=True)
        if not ok:
            failed += 1
            print(output, file=sys.stderr)
    denylist = load_denylist(os.environ.get("PUBLIC_DENYLIST"))
    if not denylist:
        print("SKIP         denylist (set PUBLIC_DENYLIST to a term file to enable)")
    findings = static_findings(ROOT, denylist)
    print(f"{'FAIL' if findings else 'PASS'}         static rules ({len(findings)} findings)")
    for f in findings:
        print(f, file=sys.stderr)
    return 1 if failed or findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
