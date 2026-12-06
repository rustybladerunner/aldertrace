"""Regression tests for defensive guards across logitpick modules."""

from __future__ import annotations

import io
import json
import unittest
from unittest import mock

from logitpick.compact import compact
from logitpick.diffparse import parse_diff
from logitpick.engine import score_question
from logitpick.gate import gate
from logitpick.mathutil import softmax
from logitpick.ollama import NextToken, TokenAlt
from logitpick.pick_payload import build_pick_payload
from logitpick.schema import MAX_STATE_CHARS, PickError, parse_request
from logitpick.serve import MAX_BODY, PickHandler, serve


class _StaticBackend:
    def __init__(self, alts: list[tuple[str, float]], generated: str = "A") -> None:
        self.alts = alts
        self.generated = generated
        self.prompts: list[str] = []

    def next_token(self, prompt: str, *, model: str) -> NextToken:
        self.prompts.append(prompt)
        return NextToken(
            generated=self.generated,
            alts=tuple(TokenAlt(token=t, logprob=lp) for t, lp in self.alts),
            eval_count=1,
            eval_duration_ns=1_000_000,
        )


class ServeRegressionTests(unittest.TestCase):
    def test_serve_refuses_non_loopback_host(self) -> None:
        orig_backend = PickHandler.backend
        self.addCleanup(setattr, PickHandler, "backend", orig_backend)
        with mock.patch("logitpick.serve.ThreadingHTTPServer") as server_cls:
            for bad_host in ("0.0.0.0", "192.168.1.10", "example.com"):
                with self.subTest(host=bad_host):
                    with self.assertRaises(ValueError):
                        serve(bad_host, 7340, backend=object())
            server_cls.assert_not_called()

            for ok_host in ("127.0.0.1", "localhost"):
                with self.subTest(host=ok_host):
                    serve(ok_host, 7340, backend=object())
            self.assertEqual(server_cls.call_count, 2)

    def test_post_rejects_oversized_body(self) -> None:
        payload = json.dumps(
            {
                "state": "ok",
                "questions": {
                    "q": {
                        "instructions": "pick one",
                        "options": {"a": "first", "b": "second"},
                    }
                },
            }
        ).encode("utf-8")
        oversized = payload + b" " * (MAX_BODY + 1 - len(payload))
        self.assertEqual(len(oversized), MAX_BODY + 1)

        handler = PickHandler.__new__(PickHandler)
        handler.path = "/v1/pick"
        handler.headers = {"Content-Length": str(len(oversized))}
        handler.rfile = io.BytesIO(oversized)
        handler.backend = _StaticBackend([("A", -0.1), ("B", -2.0)])
        sent: list[tuple[int, dict]] = []
        handler._send = lambda code, body: sent.append((code, body))

        handler.do_POST()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], 413)
        self.assertEqual(sent[0][1]["code"], "body_too_large")


class GateRegressionTests(unittest.TestCase):
    def test_model_checks_truncates_large_diff(self) -> None:
        lines = [
            "diff --git a/src/clean.py b/src/clean.py",
            "--- a/src/clean.py",
            "+++ b/src/clean.py",
            "@@ -0,0 +1,120 @@",
        ]
        for i in range(119):
            lines.append(f"+val_{i:03d} = {'x' * 70}")
        lines.append("+TAIL_SENTINEL_AFTER_4000 = 1")
        diff_text = "\n".join(lines) + "\n"

        backend = _StaticBackend([("A", -0.05), ("B", -4.0)])
        out = gate(diff_text, title="Add constants", backend=backend)
        self.assertEqual(out["verdict"], "merge")
        self.assertTrue(out["model_used"])
        self.assertEqual(len(backend.prompts), 1)
        self.assertNotIn("TAIL_SENTINEL_AFTER_4000", backend.prompts[0])


class EngineRegressionTests(unittest.TestCase):
    def test_duplicate_top_k_token_keeps_first_occurrence(self) -> None:
        backend = _StaticBackend([("A", -0.05), ("B", -1.0), ("A", -9.0)])
        out = score_question("state", "choose?", {"yes": "yes", "no": "no"}, backend, "llama3.2")
        self.assertEqual(out["choice"], "yes")
        self.assertGreater(out["probabilities"]["yes"], out["probabilities"]["no"])


class CompactRegressionTests(unittest.TestCase):
    def test_rejects_duplicate_item_ids(self) -> None:
        with self.assertRaises(ValueError):
            compact(
                {
                    "items": [
                        {"id": "r1", "kind": "read", "path": "a.py", "excerpt": "v1"},
                        {"id": "r1", "kind": "read", "path": "a.py", "excerpt": "v2"},
                    ]
                }
            )

    def test_sticky_flag_prevents_dropping_superseded_item(self) -> None:
        out = compact(
            {
                "items": [
                    {"id": "r1", "kind": "read", "path": "app.py", "excerpt": "pinned", "sticky": True},
                    {"id": "r2", "kind": "read", "path": "app.py", "excerpt": "later"},
                ]
            }
        )
        self.assertEqual(out["kept"], ["r1", "r2"])
        self.assertEqual(out["dropped"], [])
        by_id = {d["id"]: d for d in out["decisions"]}
        self.assertEqual(by_id["r1"]["reason"], "sticky")
        self.assertEqual(by_id["r2"]["reason"], "latest")


class PayloadRegressionTests(unittest.TestCase):
    def test_option_description_may_contain_equals(self) -> None:
        raw = build_pick_payload(
            from_json=None,
            state="config check",
            instructions="Which assignment?",
            option=["eq=MODE=strict", "alt=MODE=relaxed"],
            qid="cfg",
            model="llama3.2",
        )
        opts = raw["questions"]["cfg"]["options"]
        self.assertEqual(opts, {"eq": "MODE=strict", "alt": "MODE=relaxed"})


class MathRegressionTests(unittest.TestCase):
    def test_softmax_handles_large_negative_logprobs(self) -> None:
        expected = softmax([0.0, -1.0])
        for pair in ([-1000.0, -1001.0], [1000.0, 999.0]):
            with self.subTest(pair=pair):
                probs = softmax(pair)
                self.assertAlmostEqual(sum(probs), 1.0, places=12)
                self.assertAlmostEqual(probs[0], expected[0], places=12)
                self.assertAlmostEqual(probs[1], expected[1], places=12)


class SchemaRegressionTests(unittest.TestCase):
    def test_state_length_boundary(self) -> None:
        base_q = {"q": {"instructions": "pick", "options": {"a": "one", "b": "two"}}}
        req = parse_request({"state": "x" * MAX_STATE_CHARS, "questions": base_q})
        self.assertEqual(len(req.state), MAX_STATE_CHARS)

        with self.assertRaises(PickError) as ctx:
            parse_request({"state": "x" * (MAX_STATE_CHARS + 1), "questions": base_q})
        self.assertEqual(ctx.exception.code, "state_too_long")
        self.assertEqual(ctx.exception.field, "state")


class DiffParseRegressionTests(unittest.TestCase):
    def test_file_header_plus_minus_not_parsed_as_code(self) -> None:
        diff_text = (
            "diff --git a/src/app.py b/src/app.py\n"
            "--- a/src/app.py\n"
            "+++ b/src/app.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-old_value = 1\n"
            "+new_value = 2\n"
            " unchanged = 3\n"
        )
        parsed = parse_diff(diff_text)
        self.assertEqual(len(parsed.files), 1)
        self.assertEqual(parsed.files[0].path, "src/app.py")
        self.assertEqual(parsed.files[0].added, ["new_value = 2"])
        self.assertEqual(parsed.files[0].removed, ["old_value = 1"])


if __name__ == "__main__":
    unittest.main()
