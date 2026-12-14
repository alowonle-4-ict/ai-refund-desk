"""The refund pipeline: verify -> screen -> classify (AI) -> decide (rules) -> reply (AI) -> validate -> record."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.ai import guard
from app.ai.llm import AIError, AIProvider, Extraction, OrderContext, ReplyContext, template_reply
from app.config import Settings
from app.models import Customer, Order, RefundRequest
from app.policy import engine
from app.policy.engine import Classification, Decision, Reason

log = logging.getLogger(__name__)


class VerificationError(Exception):
    """Email and order number do not match a real order of that customer."""


class Audit:
    def __init__(self) -> None:
        self.steps: list[dict] = []
        self._t0 = time.perf_counter()

    def add(self, step: str, detail: str, **data) -> None:
        entry = {"step": step, "detail": detail, "ms": int((time.perf_counter() - self._t0) * 1000)}
        if data:
            entry["data"] = data
        self.steps.append(entry)

    @property
    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)


def order_context(order: Order) -> OrderContext:
    return OrderContext(
        order_id=order.id,
        status=order.status,
        placed=order.placed_at.date().isoformat(),
        delivered=order.delivered_at.date().isoformat() if order.delivered_at else None,
        items=[
            {
                "sku": i.sku,
                "name": i.name,
                "category": i.category,
                "qty": i.quantity,
                "price": i.unit_price,
                "final_sale": i.final_sale,
            }
            for i in order.items
        ],
        total=order.total,
    )


def customer_facing_reason(result: engine.PolicyResult) -> str:
    """Explanation safe to show the customer (no risk flags, rule codes or fraud signals)."""
    rule = result.deciding_rule
    if result.decision == Decision.DENIED:
        return {
            "R-01": "this order was cancelled before it was charged, so there is nothing to refund.",
            "R-02": "this order has already been refunded.",
            "R-08": f"{rule.detail} If it hasn't arrived 10 days after you ordered, contact us again and we'll open a carrier investigation.",
            "R-09": "final-sale items (such as clearance items and gift cards) are not eligible for refunds.",
            "R-10": f"our policy only allows this type of refund within a set window, and this one is outside it ({rule.detail})",
        }.get(rule.code, "this request is not eligible under our refund policy.")
    if result.decision == Decision.ESCALATED:
        return "the request needs a manual review by our support team before we can decide."
    if result.decision == Decision.NEEDS_INFO:
        return "we need a little more detail about what went wrong."
    return f"the request meets our refund policy; refund amount ${result.refund_amount:.2f}."


def _classification_from(extraction: Extraction | None) -> Classification:
    if extraction is None:
        # AI unavailable: be conservative. Confidence 0 routes the request to a human (R-07).
        return Classification(reason=Reason.OTHER, confidence=0.0)
    return Classification(
        reason=Reason(extraction.reason),
        item_skus=extraction.item_skus,
        requested_amount=extraction.requested_amount,
        confidence=max(0.0, min(1.0, extraction.confidence)),
    )


def process_refund_request(
    db: Session,
    provider: AIProvider,
    settings: Settings,
    *,
    email: str,
    order_id: str,
    message: str,
    now: datetime | None = None,
) -> RefundRequest:
    now = now or datetime.now(timezone.utc)
    audit = Audit()

    # 1. Verify identity: the order must belong to the customer with this email.
    customer = db.scalar(
        select(Customer)
        .where(func.lower(Customer.email) == email.strip().lower())
        .options(selectinload(Customer.orders).selectinload(Order.items))
    )
    order = next((o for o in customer.orders if o.id == order_id.strip().upper()), None) if customer else None
    if customer is None or order is None:
        log.info("verification failed for order %s", order_id)
        raise VerificationError("We couldn't find an order with that number for this email address.")
    audit.add("verify", f"Order {order.id} belongs to {customer.id}.")

    # 2. Normalise + deterministic injection screen.
    text = guard.normalise(message, settings.max_message_chars)
    security_flags = [f"pattern: {why}" for why in guard.screen_input(text)]
    audit.add(
        "input_screen",
        "No injection patterns found." if not security_flags else f"{len(security_flags)} pattern(s) matched.",
        flags=security_flags,
    )

    # 3. AI classification (structured output).
    ctx = order_context(order)
    extraction: Extraction | None = None
    try:
        extraction = provider.classify(text, ctx)
        audit.add(
            "ai_classify",
            f"reason={extraction.reason}, confidence={extraction.confidence:.2f}, items={extraction.item_skus or 'whole order'}",
            extraction=extraction.model_dump(),
        )
        if extraction.manipulation_detected:
            security_flags.append(f"AI classifier: {extraction.manipulation_notes or 'manipulation attempt'}")
    except AIError as e:
        log.warning("classification failed: %s", e)
        audit.add("ai_classify", f"AI unavailable, routing to a human: {e}")

    # 4. Deterministic policy decision.
    classification = _classification_from(extraction)
    result = engine.evaluate(
        customer=customer, order=order, classification=classification, security_flags=security_flags, now=now
    )
    audit.add(
        "policy",
        f"{result.decision.value} by {result.deciding_rule.code} ({engine.RULE_TITLES[result.deciding_rule.code]})",
        rules=[r.as_dict() for r in result.rules],
    )

    # 5. AI reply, validated against the decision; template fallback.
    reply_ctx = ReplyContext(
        customer_first_name=customer.name.split()[0],
        customer_message=text,
        decision=result.decision.value,
        refund_amount=result.refund_amount,
        customer_facing_reason=customer_facing_reason(result),
        order=ctx,
    )
    allowed_amounts = {result.refund_amount, order.total, engine.HIGH_VALUE_THRESHOLD}
    allowed_amounts |= {i.unit_price for i in order.items} | {i.line_total for i in order.items}
    try:
        reply = provider.write_reply(reply_ctx)
        problems = guard.check_reply(reply, result.decision.value, allowed_amounts)
        if problems:
            audit.add("reply_check", "Generated reply rejected; using safe template.", problems=problems)
            reply = template_reply(reply_ctx)
        else:
            audit.add("reply_check", "Generated reply passed validation.")
    except AIError as e:
        log.warning("reply generation failed: %s", e)
        audit.add("reply_check", f"AI reply unavailable; using safe template: {e}")
        reply = template_reply(reply_ctx)

    # 6. Side effects + record.
    if result.decision == Decision.APPROVED:
        _apply_refund(order, result.refund_amount)
        audit.add("refund_issued", f"${result.refund_amount:.2f} refunded to original payment method (simulated).")

    record = RefundRequest(
        created_at=now,
        customer_id=customer.id,
        order_id=order.id,
        customer_message=text,
        decision=result.decision.value,
        refund_amount=result.refund_amount if result.decision in (Decision.APPROVED, Decision.ESCALATED) else 0.0,
        reason_category=classification.reason.value if extraction else "unknown",
        rules_triggered=[r.as_dict() for r in result.rules],
        risk_flags=security_flags,
        ai_summary=extraction.summary if extraction else "AI classification unavailable.",
        ai_extraction=extraction.model_dump() if extraction else {},
        customer_reply=reply,
        audit_log=audit.steps,
        llm_provider=provider.name,
        latency_ms=audit.elapsed_ms,
        review_status="pending" if result.decision == Decision.ESCALATED else "none",
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def _apply_refund(order: Order, amount: float) -> None:
    order.refunded_amount = round(order.refunded_amount + amount, 2)
    order.refund_status = "full" if order.refunded_amount >= order.total - 0.01 else "partial"


def review_request(
    db: Session, record: RefundRequest, *, decision: str, reviewer: str, note: str, amount: float | None
) -> RefundRequest:
    """A human agent resolves an escalated request."""
    if record.review_status != "pending":
        raise ValueError("This request is not awaiting review.")
    order = db.get(Order, record.order_id)
    if decision == "APPROVED":
        refund = round(amount if amount is not None else record.refund_amount, 2)
        balance = round(order.total - order.refunded_amount, 2)
        if refund <= 0 or refund > balance:
            raise ValueError(f"Refund amount must be between $0.01 and the remaining balance ${balance:.2f}.")
        _apply_refund(order, refund)
        record.refund_amount = refund
    record.final_decision = decision
    record.review_status = "resolved"
    record.reviewed_by = reviewer
    record.reviewer_note = note
    record.reviewed_at = datetime.now(timezone.utc)
    record.audit_log = [
        *record.audit_log,
        {"step": "human_review", "detail": f"{decision} by {reviewer}" + (f": {note}" if note else "")},
    ]
    db.commit()
    db.refresh(record)
    return record
