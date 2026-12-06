"""Context cap, compaction limit, spend ledger and budget stop. No model."""

from __future__ import annotations

import unittest
from decimal import Decimal

from logitpick.context import (
    COMPACT_AT,
    MAX_RESULT,
    BudgetExceeded,
    ContextTooLarge,
    MeteredBackend,
    Spend,
    UnpricedModel,
    cap_result,
    cost_usd,
)
from logitpick.engine import pick
from logitpick.gate import gate
from logitpick.ollama import NextToken, TokenAlt
from logitpick.schema import parse_request

PRICED = "jev-1.13.0"  # a PRICE entry that passes the schema's tag check


class CountingBackend:
    def __init__(self, prompt_eval_count: int | None = None) -> None:
        self.calls = 0
        self.prompts: list[str] = []
        self.prompt_eval_count = prompt_eval_count

    def next_token(self, prompt: str, *, model: str) -> NextToken:
        self.calls += 1
        self.prompts.append(prompt)
        return NextToken(
            generated="A",
            alts=(TokenAlt("A", -0.05), TokenAlt("B", -3.3)),
            eval_count=1,
            eval_duration_ns=1_000_000,
            prompt_eval_count=self.prompt_eval_count,
        )


def _request(state: str, model: str, questions: int = 1) -> object:
    return parse_request(
        {
            "state": state,
            "model": model,
            "questions": {
                f"q{i}": {"instructions": f"Question {i}?", "options": {"yes": "yes", "no": "no"}}
                for i in range(questions)
            },
        }
    )


class CapTests(unittest.TestCase):
    def test_short_result_is_unchanged(self) -> None:
        self.assertEqual(cap_result("abc", source="x"), "abc")

    def test_long_result_is_cut_to_the_cap_with_a_note(self) -> None:
        text = "x" * (MAX_RESULT * 3)
        out = cap_result(text, source="the diff file")
        self.assertEqual(len(out), MAX_RESULT)
        self.assertIn("more chars; read them from the diff file", out)
        cut = int(out.rsplit("[truncated: ", 1)[1].split(" ", 1)[0])
        self.assertEqual(cut, len(text) - MAX_RESULT)

    def test_gate_with_huge_diff_and_body_stays_valid(self) -> None:
        added = "".join(f"+line {i}\n" for i in range(5000))
        diff = f"diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -0,0 +1,5000 @@\n{added}"
        backend = CountingBackend()
        out = gate(diff, title="t", body="b" * 50_000, backend=MeteredBackend(backend))
        self.assertEqual(backend.calls, 1)
        self.assertIn("[truncated:", backend.prompts[0])
        self.assertIn("description_matches", [c["id"] for c in out["checks"]])


class CompactTests(unittest.TestCase):
    def test_prompt_over_compact_at_is_refused_unsent(self) -> None:
        backend = CountingBackend()
        metered = MeteredBackend(backend)
        with self.assertRaises(ContextTooLarge):
            metered.next_token("w" * (COMPACT_AT * 4 + 8), model="llama3.2")
        self.assertEqual(backend.calls, 0)

    def test_full_size_schema_request_fits(self) -> None:
        backend = CountingBackend()
        pick(_request("s" * 8000, "llama3.2", questions=8), MeteredBackend(backend))
        self.assertEqual(backend.calls, 8)


class SpendTests(unittest.TestCase):
    def test_local_model_is_free_and_logged(self) -> None:
        spend = Spend()
        pick(_request("rename a button", "llama3.2", questions=2), MeteredBackend(CountingBackend(), spend))
        self.assertEqual(spend.spent_usd, Decimal(0))
        self.assertEqual(len(spend.calls), 2)

    def test_priced_model_accumulates_reported_tokens(self) -> None:
        spend = Spend(budget_usd=Decimal("1"))
        metered = MeteredBackend(CountingBackend(prompt_eval_count=1000), spend)
        pick(_request("state", PRICED, questions=3), metered)
        self.assertEqual(spend.spent_usd, 3 * cost_usd(PRICED, 1000, 1))
        self.assertEqual(spend.calls[-1]["spent_usd"], str(spend.spent_usd))

    def test_budget_stop_sends_nothing_past_the_budget(self) -> None:
        per_call = cost_usd(PRICED, 1000, 1)
        spend = Spend(budget_usd=per_call * 2)
        backend = CountingBackend(prompt_eval_count=1000)
        metered = MeteredBackend(backend, spend)
        prompt = "p" * 4000  # estimates to 1,000 tokens
        metered.next_token(prompt, model=PRICED)
        metered.next_token(prompt, model=PRICED)
        with self.assertRaises(BudgetExceeded):
            metered.next_token(prompt, model=PRICED)
        self.assertEqual(backend.calls, 2)
        self.assertLessEqual(spend.spent_usd, spend.budget_usd)

    def test_concurrent_questions_cannot_overshoot(self) -> None:
        spend = Spend(budget_usd=cost_usd(PRICED, 10, 1) * 2)
        backend = CountingBackend(prompt_eval_count=10)
        with self.assertRaises(BudgetExceeded):
            pick(_request("s" * 20, PRICED, questions=8), MeteredBackend(backend, spend))
        self.assertLessEqual(spend.spent_usd + spend.reserved_usd, spend.budget_usd)

    def test_unpriced_cloud_model_is_refused(self) -> None:
        backend = CountingBackend()
        with self.assertRaises(UnpricedModel):
            MeteredBackend(backend).next_token("hi", model="gpt-oss:120b-cloud")
        self.assertEqual(backend.calls, 0)


class OrderTests(unittest.TestCase):
    def test_questions_share_the_stable_prefix(self) -> None:
        backend = CountingBackend()
        state = "the run's shared state"
        pick(_request(state, "llama3.2", questions=3), MeteredBackend(backend))
        first, *rest = backend.prompts
        prefix = first[: first.index(state) + len(state)]
        self.assertTrue(prefix.startswith("Reply with exactly one letter"))
        for prompt in rest:
            self.assertTrue(prompt.startswith(prefix))


if __name__ == "__main__":
    unittest.main()
