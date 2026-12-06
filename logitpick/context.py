"""Context and spend limits for every Jev model call.

Every limit is a named constant with its reason beside it. `MeteredBackend` wraps
any Backend, so `pick`, `gate` and `serve` all pass through the same checks.
"""

from __future__ import annotations

import argparse
import logging
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from .ollama import Backend, NextToken, OllamaUnreachable
from .schema import MAX_STATE_CHARS

log = logging.getLogger("logitpick.spend")

# Characters one tool or fetch result may put into a prompt. Half the state limit,
# so a capped result plus PR title and body still fits under MAX_STATE_CHARS.
MAX_RESULT = MAX_STATE_CHARS // 2

# Prompt tokens above which a call is refused until the caller compacts
# (`python -m logitpick compact`). Ollama has defaulted to a 4,096-token context
# and silently drops the oldest tokens past it, which are the fixed instructions.
# A full-size schema-valid request is about 3,400 tokens, so only uncompacted
# history reaches this. Price: every prompt token is paid once per question, so a
# 4,000-token prompt over 8 questions at the chat rate below is $0.0128 per pick.
COMPACT_AT = 4_000

# Characters per token for the COMPACT_AT size check (English text averages near 4).
CHARS_PER_TOKEN = 4

# Tokens Ollama's chat template adds around the prompt. The budget reserves the
# prompt's UTF-8 byte count plus this: a byte-level tokenizer never emits more
# tokens than bytes, so the reservation is an upper bound and the settled charge
# (Ollama's prompt_eval_count) cannot take the run past its budget.
TEMPLATE_TOKENS = 256

# Default per-run budget in USD. Local models cost $0, so this only bites when a
# priced model is used; a run needs an explicit, larger budget to spend more.
RUN_BUDGET_USD = Decimal("0.05")

# USD per million tokens: (input, output). Rates are the snapshot the v002 study
# recorded on 2026-09-19 (study-execution/transport.py); verify before a live run.
PRICE: dict[str, tuple[Decimal, Decimal]] = {
    "jev-1.13.0": (Decimal("0.042"), Decimal("0")),
    "typesafe/jev-1.13": (Decimal("0.042"), Decimal("0")),
    "openai/gpt-4.1-mini": (Decimal("0.40"), Decimal("1.60")),
}

# Ollama tags that run on someone else's hardware and bill for it. Such a model
# must have a PRICE entry; an unpriced cloud model is refused, never assumed free.
CLOUD_TAG_MARKERS = ("-cloud", ":cloud")

# Request order is most stable first (tools, then system prompt, then conversation)
# so a prefix cache can reuse it. Jev's /api/generate calls carry no tools or system
# field: the frozen TEMPLATE puts its fixed instructions first, then the run's state,
# then the per-question text, so every question in one pick shares that prefix.
# tests/test_context.py fails if the order changes.


class BudgetExceeded(RuntimeError):
    """The next call would take the run past its budget. Nothing was sent."""


class ContextTooLarge(ValueError):
    """The prompt is above COMPACT_AT. Compact the trace and call again."""


class UnpricedModel(ValueError):
    """A billed model with no PRICE entry. Add its rate before calling it."""


def cap_result(text: str, *, source: str, limit: int = MAX_RESULT) -> str:
    """Cut `text` at `limit` chars where it is made, saying how to get the rest."""
    if len(text) <= limit:
        return text
    note = f"\n[truncated: {len(text) - limit} more chars; read them from {source}]"
    return text[: max(0, limit - len(note))] + note


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def max_prompt_tokens(text: str) -> int:
    """Upper bound on the prompt tokens Ollama will report for `text`."""
    return len(text.encode("utf-8")) + TEMPLATE_TOKENS


def parse_budget(text: str) -> Decimal:
    """argparse type for --budget-usd: a finite, non-negative dollar amount."""
    try:
        value = Decimal(text)
    except ArithmeticError:
        raise argparse.ArgumentTypeError(f"not a dollar amount: {text!r}") from None
    if not value.is_finite() or value < 0:
        raise argparse.ArgumentTypeError(f"budget must be a finite amount >= 0, got {text!r}")
    return value


def price_for(model: str) -> tuple[Decimal, Decimal]:
    if model in PRICE:
        return PRICE[model]
    if any(marker in model for marker in CLOUD_TAG_MARKERS):
        raise UnpricedModel(f"{model} is billed but has no PRICE entry")
    return (Decimal(0), Decimal(0))  # a local Ollama model on loopback


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    rate_in, rate_out = price_for(model)
    return (rate_in * input_tokens + rate_out * output_tokens) / Decimal(1_000_000)



@dataclass
class Spend:
    """Running spend for one run. Reserve the worst case before a call, settle after."""

    budget_usd: Decimal = RUN_BUDGET_USD
    spent_usd: Decimal = Decimal(0)
    reserved_usd: Decimal = Decimal(0)
    calls: list[dict] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reserve(self, model: str, prompt_tokens: int, max_output_tokens: int) -> Decimal:
        worst = cost_usd(model, prompt_tokens, max_output_tokens)
        with self._lock:
            self._start_period()
            if self.spent_usd + self.reserved_usd + worst > self.budget_usd:
                raise BudgetExceeded(
                    f"call to {model} could cost ${worst}; "
                    f"spent ${self.spent_usd} of ${self.budget_usd}"
                )
            self.reserved_usd += worst
        return worst

    def release(self, reservation: Decimal) -> None:
        """Return a reservation for a call that was never sent."""
        with self._lock:
            self.reserved_usd -= reservation

    def settle(self, reservation: Decimal, model: str, input_tokens: int, output_tokens: int) -> Decimal:
        cost = cost_usd(model, input_tokens, output_tokens)
        with self._lock:
            self._start_period()
            self.reserved_usd -= reservation
            self.spent_usd += cost
            row = {
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": str(cost),
                "spent_usd": str(self.spent_usd),
            }
            self.calls.append(row)
        if cost > reservation:
            log.warning("model call cost $%s, above its $%s reservation", cost, reservation)
        log.info("model call %s", row)
        return cost

    def _start_period(self) -> None:
        """Called under the lock before every change. A run has one period: its life."""

    def summary(self) -> dict:
        return {
            "budget_usd": str(self.budget_usd),
            "spent_usd": str(self.spent_usd),
            "calls": len(self.calls),
        }


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


@dataclass
class DailySpend(Spend):
    """A server's spend: the budget applies per UTC day and resets at midnight.

    Reservations still in flight carry over, so a call started before midnight
    is settled against the new day and can never be lost from the ledger.
    """

    today: Callable[[], date] = _utc_today
    day: date | None = None

    def _start_period(self) -> None:
        current = self.today()
        if self.day != current:
            if self.day is not None:
                log.info("spend reset for %s; %s spent on %s", current, self.spent_usd, self.day)
            self.day = current
            self.spent_usd = Decimal(0)
            self.calls.clear()

    def summary(self) -> dict:
        with self._lock:
            self._start_period()
            return {**super().summary(), "day": str(self.day)}


class MeteredBackend:
    """Refuse oversized prompts and over-budget calls before they are sent."""

    # Jev calls ask for one token (`num_predict=1` in OllamaBackend).
    MAX_OUTPUT_TOKENS = 1

    def __init__(self, backend: Backend, spend: Spend | None = None) -> None:
        self.backend = backend
        self.spend = spend or Spend()

    def next_token(self, prompt: str, *, model: str) -> NextToken:
        estimated = estimate_tokens(prompt)
        if estimated > COMPACT_AT:
            raise ContextTooLarge(
                f"prompt is about {estimated} tokens (limit {COMPACT_AT}); "
                "compact the trace with `python -m logitpick compact` first"
            )
        ceiling = max_prompt_tokens(prompt)
        reservation = self.spend.reserve(model, ceiling, self.MAX_OUTPUT_TOKENS)
        try:
            result = self.backend.next_token(prompt, model=model)
        except OllamaUnreachable:
            self.spend.release(reservation)  # never connected, so never billed
            raise
        # Any other failure keeps its reservation: the request may have been billed.
        input_tokens = result.prompt_eval_count if result.prompt_eval_count is not None else ceiling
        output_tokens = result.eval_count if result.eval_count is not None else self.MAX_OUTPUT_TOKENS
        self.spend.settle(reservation, model, input_tokens, output_tokens)
        return result
