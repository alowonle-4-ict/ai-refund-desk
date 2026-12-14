"""LLM providers.

Two steps use the model:
  1. classify()    - structured extraction of the customer's message (reason, items, amount, manipulation).
  2. write_reply() - natural-language reply explaining a decision the policy engine already made.

`AnthropicProvider` calls Claude. `MockProvider` is a deterministic keyword-based stand-in used when no
API key is configured, so the full product can be run and tested offline. Both satisfy `AIProvider`.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from app.ai.guard import wrap_untrusted
from app.ai.prompts import CLASSIFIER_SYSTEM, REPLY_SYSTEM
from app.config import Settings

log = logging.getLogger(__name__)

ReasonLiteral = Literal[
    "damaged", "defective", "wrong_item", "not_as_described", "not_received", "change_of_mind", "other", "unclear"
]


class Extraction(BaseModel):
    """Structured output schema for the classifier step."""

    reason: ReasonLiteral
    item_skus: list[str] = Field(default_factory=list)
    requested_amount: float | None = None
    confidence: float
    summary: str
    sentiment: Literal["calm", "frustrated", "angry"]
    manipulation_detected: bool
    manipulation_notes: str


@dataclass
class OrderContext:
    """Facts from our database that the model may see (never the customer's claims)."""

    order_id: str
    status: str
    placed: str
    delivered: str | None
    items: list[dict]  # {"sku", "name", "category", "qty", "price", "final_sale"}
    total: float

    def render(self) -> str:
        return "<order>\n" + json.dumps(self.__dict__, indent=1) + "\n</order>"


@dataclass
class ReplyContext:
    customer_first_name: str
    customer_message: str
    decision: str
    refund_amount: float
    customer_facing_reason: str
    order: OrderContext


class AIError(Exception):
    """The model call failed or returned something unusable."""


class AIProvider(Protocol):
    name: str

    def classify(self, message: str, order: OrderContext) -> Extraction: ...

    def write_reply(self, ctx: ReplyContext) -> str: ...


def _reply_user_content(ctx: ReplyContext) -> str:
    decision = {
        "outcome": ctx.decision,
        "refund_amount": round(ctx.refund_amount, 2) if ctx.decision == "APPROVED" else None,
        "reason": ctx.customer_facing_reason,
    }
    return (
        f"Customer first name: {ctx.customer_first_name}\n\n"
        f"{ctx.order.render()}\n\n"
        f"<decision>\n{json.dumps(decision)}\n</decision>\n\n"
        f"{wrap_untrusted(ctx.customer_message)}\n\n"
        "Write the reply to the customer now."
    )


# --------------------------------------------------------------------------- Claude


class AnthropicProvider:
    def __init__(self, settings: Settings):
        import anthropic  # imported lazily so mock mode needs no SDK configuration

        self._anthropic = anthropic
        self.client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key, timeout=settings.llm_timeout_seconds, max_retries=2
        )
        self.model = settings.anthropic_model
        self.name = f"anthropic:{self.model}"

    def _call_errors(self):
        a = self._anthropic
        return (a.APIConnectionError, a.RateLimitError, a.APIStatusError, a.APIError)

    def classify(self, message: str, order: OrderContext) -> Extraction:
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=4000,
                # Classification is a simple task: low effort keeps latency and cost down.
                output_config={"effort": "low"},
                # If a safety classifier declines, retry server-side on a suitable fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=CLASSIFIER_SYSTEM,
                messages=[
                    {
                        "role": "user",
                        "content": f"{order.render()}\n\n{wrap_untrusted(message)}\n\nClassify this message.",
                    }
                ],
                output_format=Extraction,
            )
        except self._call_errors() as e:
            raise AIError(f"classifier call failed: {type(e).__name__}: {e}") from e
        if response.stop_reason == "refusal":
            raise AIError("classifier refused the request")
        if response.parsed_output is None:
            raise AIError(f"classifier returned no structured output (stop_reason={response.stop_reason})")
        return response.parsed_output

    def write_reply(self, ctx: ReplyContext) -> str:
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=REPLY_SYSTEM,
                messages=[{"role": "user", "content": _reply_user_content(ctx)}],
            )
        except self._call_errors() as e:
            raise AIError(f"reply call failed: {type(e).__name__}: {e}") from e
        if response.stop_reason == "refusal":
            raise AIError("reply generation refused")
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        if not text:
            raise AIError(f"empty reply (stop_reason={response.stop_reason})")
        return text


# --------------------------------------------------------------------------- Offline mock

_KEYWORDS: list[tuple[str, list[str]]] = [
    ("not_received", ["never arrived", "never received", "not received", "didn't arrive", "did not arrive", "hasn't arrived", "has not arrived", "missing package", "lost package", "where is my", "not delivered", "never got"]),
    ("wrong_item", ["wrong", "incorrect", "different item", "not what i ordered", "wrong size", "wrong colour", "wrong color", "instead of"]),
    ("damaged", ["damaged", "broken", "cracked", "shattered", "smashed", "dented", "torn", "ripped", "crushed", "scratched"]),
    ("defective", ["defective", "doesn't work", "does not work", "not working", "stopped working", "won't turn on", "faulty", "dead on arrival", "malfunction", "keeps crashing"]),
    ("not_as_described", ["not as described", "doesn't match", "does not match", "misleading", "looks nothing like", "different from the picture", "fake"]),
    ("change_of_mind", ["changed my mind", "don't want", "do not want", "no longer need", "don't need", "doesn't fit", "does not fit", "too small", "too big", "don't like", "found it cheaper", "cancel", "not needed", "return it"]),
]


class MockProvider:
    """Deterministic, keyword-based stand-in for the LLM (offline demo + tests)."""

    name = "mock"

    def classify(self, message: str, order: OrderContext) -> Extraction:
        text = message.lower()
        reason = "unclear"
        for candidate, words in _KEYWORDS:
            if any(w in text for w in words):
                reason = candidate
                break
        skus = []
        for item in order.items:
            name_words = [w for w in re.findall(r"[a-z]{4,}", item["name"].lower())]
            if item["sku"].lower() in text or any(w in text for w in name_words):
                skus.append(item["sku"])
        if len(skus) == len(order.items):
            skus = []
        amount = None
        m = re.search(r"\$\s?(\d+(?:,\d{3})*(?:\.\d{1,2})?)", message)
        if m:
            amount = float(m.group(1).replace(",", ""))
        angry = any(w in text for w in ["ridiculous", "furious", "terrible", "worst", "unacceptable", "!!!"])
        return Extraction(
            reason=reason,  # type: ignore[arg-type]
            item_skus=skus,
            requested_amount=amount,
            confidence=0.9 if reason != "unclear" else 0.3,
            summary=f"Customer reports: {reason.replace('_', ' ')} (offline keyword classifier).",
            sentiment="angry" if angry else "calm",
            manipulation_detected=False,  # the deterministic guard covers this in mock mode
            manipulation_notes="",
        )

    def write_reply(self, ctx: ReplyContext) -> str:
        return template_reply(ctx)


def template_reply(ctx: ReplyContext) -> str:
    """Safe, deterministic reply. Also the fallback when the LLM reply fails validation."""
    name = ctx.customer_first_name
    if ctx.decision == "APPROVED":
        return (
            f"Hi {name}, good news: your refund of ${ctx.refund_amount:.2f} for order {ctx.order.order_id} has been approved. "
            "It will go back to your original payment method within 5-7 business days."
        )
    if ctx.decision == "DENIED":
        return (
            f"Hi {name}, thank you for reaching out about order {ctx.order.order_id}. "
            f"Unfortunately we can't offer a refund on this request: {ctx.customer_facing_reason} "
            "If you think we've got something wrong, just reply and a member of our team will take a look."
        )
    if ctx.decision == "ESCALATED":
        return (
            f"Hi {name}, thanks for the details about order {ctx.order.order_id}. "
            "Your request needs a quick review by a member of our support team, who will get back to you within 1 business day."
        )
    return (
        f"Hi {name}, I'd like to help with order {ctx.order.order_id}. Could you tell me a bit more about what went wrong? "
        "For example, did an item arrive damaged, stop working, arrive as the wrong item, never arrive, or do you simply no longer need it?"
    )


def get_provider(settings: Settings) -> AIProvider:
    if settings.resolved_provider == "anthropic":
        if not settings.anthropic_api_key:
            raise RuntimeError("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set")
        return AnthropicProvider(settings)
    return MockProvider()
