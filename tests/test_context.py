"""Context cap, compaction limit, spend ledger and budget stop. No model."""

from __future__ import annotations

import argparse
import threading
import unittest
from datetime import date
from decimal import Decimal

from logitpick.context import (
    COMPACT_AT,
    MAX_RESULT,
    BudgetExceeded,
    ContextTooLarge,
    DailySpend,
    MeteredBackend,
    Spend,
    UnpricedModel,
    cap_result,
    cost_usd,
    max_prompt_tokens,
    parse_budget,
)
from logitpick.engine import pick
from logitpick.gate import gate
from logitpick.ollama import NextToken, OllamaError, OllamaUnreachable, TokenAlt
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
        metered = MeteredBackend(CountingBackend(prompt_eval_count=100), spend)
        pick(_request("state", PRICED, questions=3), metered)
        self.assertEqual(spend.spent_usd, 3 * cost_usd(PRICED, 100, 1))
        self.assertEqual(spend.calls[-1]["spent_usd"], str(spend.spent_usd))

    def test_budget_stop_sends_nothing_past_the_budget(self) -> None:
        prompt = "p" * 4000
        per_call = cost_usd(PRICED, max_prompt_tokens(prompt), 1)
        spend = Spend(budget_usd=per_call * 2)
        backend = CountingBackend(prompt_eval_count=max_prompt_tokens(prompt))
        metered = MeteredBackend(backend, spend)
        metered.next_token(prompt, model=PRICED)
        metered.next_token(prompt, model=PRICED)
        with self.assertRaises(BudgetExceeded):
            metered.next_token(prompt, model=PRICED)
        self.assertEqual(backend.calls, 2)
        self.assertLessEqual(spend.spent_usd, spend.budget_usd)

    def test_concurrent_calls_in_flight_cannot_overshoot(self) -> None:
        # Every call blocks inside the backend until all 6 threads have tried, so
        # the budget check must count reservations, not only settled spend.
        prompt = "q" * 40
        spend = Spend(budget_usd=cost_usd(PRICED, max_prompt_tokens(prompt), 1) * 2)
        release = threading.Event()

        class Blocking(CountingBackend):
            def next_token(self, prompt: str, *, model: str) -> NextToken:
                release.wait(5)
                return super().next_token(prompt, model=model)

        backend = Blocking(prompt_eval_count=10)
        metered = MeteredBackend(backend, spend)
        refused: list[BudgetExceeded] = []

        def call() -> None:
            try:
                metered.next_token(prompt, model=PRICED)
            except BudgetExceeded as e:
                refused.append(e)

        threads = [threading.Thread(target=call) for _ in range(6)]
        for t in threads:
            t.start()
        for _ in range(500):
            if len(refused) == 4:
                break
            threading.Event().wait(0.01)
        self.assertEqual(len(refused), 4)  # decided while 2 calls were still in flight
        release.set()
        for t in threads:
            t.join()
        self.assertEqual(backend.calls, 2)
        self.assertEqual(spend.reserved_usd, 0)

    def test_reservation_bounds_the_reported_charge_for_non_ascii_text(self) -> None:
        prompt = "日本語のテキスト" * 50  # 3 UTF-8 bytes per char; chars/4 would under-reserve
        reported = len(prompt.encode("utf-8")) + 100
        spend = Spend(budget_usd=cost_usd(PRICED, max_prompt_tokens(prompt), 1) * Decimal("1.5"))
        metered = MeteredBackend(CountingBackend(prompt_eval_count=reported), spend)
        metered.next_token(prompt, model=PRICED)
        with self.assertRaises(BudgetExceeded):  # a chars/4 reservation would let this one through
            metered.next_token(prompt, model=PRICED)
        self.assertLessEqual(spend.spent_usd, spend.budget_usd)

    def test_unreachable_backend_returns_its_reservation(self) -> None:
        class Down:
            def next_token(self, prompt: str, *, model: str) -> NextToken:
                raise OllamaUnreachable("connection refused")

        spend = Spend(budget_usd=Decimal("1"))
        with self.assertRaises(OllamaUnreachable):
            MeteredBackend(Down(), spend).next_token("hi", model=PRICED)
        self.assertEqual(spend.reserved_usd, 0)

    def test_failure_after_connecting_keeps_its_reservation(self) -> None:
        class Broken:
            def next_token(self, prompt: str, *, model: str) -> NextToken:
                raise OllamaError("Ollama HTTP 500")

        spend = Spend(budget_usd=Decimal("1"))
        with self.assertRaises(OllamaError):
            MeteredBackend(Broken(), spend).next_token("hi", model=PRICED)
        self.assertGreater(spend.reserved_usd, 0)

    def test_budget_flag_rejects_non_finite_and_negative_values(self) -> None:
        self.assertEqual(parse_budget("0.25"), Decimal("0.25"))
        self.assertEqual(parse_budget("0"), Decimal(0))
        for bad in ("abc", "NaN", "Infinity", "-1"):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                parse_budget(bad)

    def test_unpriced_cloud_model_is_refused(self) -> None:
        backend = CountingBackend()
        with self.assertRaises(UnpricedModel):
            MeteredBackend(backend).next_token("hi", model="gpt-oss:120b-cloud")
        self.assertEqual(backend.calls, 0)


class DailySpendTests(unittest.TestCase):
    def test_budget_resets_on_the_next_utc_day(self) -> None:
        clock = [date(2026, 12, 6)]
        prompt = "p" * 400
        spend = DailySpend(budget_usd=cost_usd(PRICED, max_prompt_tokens(prompt), 1), today=lambda: clock[0])
        metered = MeteredBackend(CountingBackend(prompt_eval_count=10), spend)
        metered.next_token(prompt, model=PRICED)
        with self.assertRaises(BudgetExceeded):
            metered.next_token(prompt, model=PRICED)
        clock[0] = date(2026, 12, 7)
        metered.next_token(prompt, model=PRICED)
        self.assertEqual(spend.summary()["day"], "2026-12-07")
        self.assertEqual(spend.summary()["calls"], 1)

    def test_a_call_in_flight_at_midnight_settles_on_the_new_day(self) -> None:
        clock = [date(2026, 12, 6)]
        spend = DailySpend(budget_usd=Decimal("1"), today=lambda: clock[0])
        reservation = spend.reserve(PRICED, 100, 1)
        clock[0] = date(2026, 12, 7)
        spend.settle(reservation, PRICED, 100, 1)
        self.assertEqual(spend.reserved_usd, 0)
        self.assertEqual(spend.spent_usd, cost_usd(PRICED, 100, 1))

    def test_a_plain_run_spend_never_resets(self) -> None:
        spend = Spend(budget_usd=Decimal("1"))
        spend.settle(spend.reserve(PRICED, 100, 1), PRICED, 100, 1)
        self.assertEqual(spend.summary()["calls"], 1)
        self.assertNotIn("day", spend.summary())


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
