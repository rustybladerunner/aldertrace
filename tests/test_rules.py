"""Each static rule in check.py fails on a seeded violation; the real repo passes."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import check

NOREPLY = "1+x@users.noreply.github.com"
PERSONAL = "me" + "@example.com"  # split so check.py does not flag this file


def make_repo(files: dict[str, str], email: str = NOREPLY) -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "d").mkdir()
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    env = ["-c", f"user.email={email}", "-c", "user.name=x"]
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "-q"], ["add", "."], [*env, "commit", "-qm", "m"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, env=clean)
    return root


def lines(findings: list[check.Finding]) -> list[tuple[str, int, str]]:
    return [(f.path, f.line, f.rule) for f in findings]


class StaticRules(unittest.TestCase):
    def test_machine_path_fails_with_file_and_line(self) -> None:
        bad = "ok\n" + "/ho" + "me/alice/x"
        root = make_repo({"a.txt": bad})
        self.assertEqual(lines(check.check_privacy(root, [])), [("a.txt", 2, "machine path")])

    def test_credential_fails_and_never_echoes_the_value(self) -> None:
        secret = "sk-" + "A" * 24
        root = make_repo({"a.txt": f"key = {secret}\n"})
        found = check.check_privacy(root, [])
        self.assertEqual(lines(found), [("a.txt", 1, "credential shape")])
        self.assertNotIn(secret, str(found))

    def test_non_noreply_email_fails_but_noreply_passes(self) -> None:
        root = make_repo({"a.txt": PERSONAL + "\n", "b.txt": NOREPLY + "\n"})
        self.assertEqual(lines(check.check_privacy(root, [])), [("a.txt", 1, "non-noreply email")])

    def test_denylisted_term_is_case_insensitive_and_word_bounded(self) -> None:
        root = make_repo({"a.txt": "ZZ-Fake-Codename here\nzz-fake-codenames\n"})
        self.assertEqual(
            lines(check.check_privacy(root, ["zz-fake-codename"])),
            [("a.txt", 1, "denylisted term")],
        )

    def test_denylist_file_ignores_comments_and_missing_file(self) -> None:
        f = Path(tempfile.mkdtemp()) / "d.txt"
        f.write_text("# c\nzz-fake-codename  # trailing\n\n", encoding="utf-8")
        self.assertEqual(check.load_denylist(str(f)), ["zz-fake-codename"])
        self.assertEqual(check.load_denylist(None), [])
        self.assertEqual(check.load_denylist("/nonexistent/zz"), [])

    def test_commit_email_must_be_noreply(self) -> None:
        self.assertEqual(check.check_commit_emails(make_repo({"a": "x"})), [])
        bad = check.check_commit_emails(make_repo({"a": "x"}, email=PERSONAL))
        self.assertEqual([f.rule for f in bad], ["commit email is not GitHub noreply"])

    def test_broken_relative_link_fails(self) -> None:
        root = make_repo({"a.md": "[ok](a.md) [web](https://x.y) [no](gone.md#s)\n"})
        self.assertEqual(lines(check.check_links(root)), [("a.md", 1, "broken relative link")])

    def test_real_repo_is_clean(self) -> None:
        # The denylist itself is private; its matching is covered above.
        self.assertEqual(check.static_findings(check.ROOT, denylist=[]), [])


if __name__ == "__main__":
    unittest.main()
