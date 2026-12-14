"""Deterministic refund policy engine.

This module is the *only* place a refund decision is made. It takes facts from
our own database (order, items, customer, refund history) plus the AI's
classification of the customer's message, and applies the rules in
refund_policy.md in order. The LLM cannot change the outcome: at most it can
classify the reason, and an unclear or suspicious classification only ever
makes the outcome more conservative (NEEDS_INFO / ESCALATED).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from app.models import Customer, Order, OrderItem


class Decision(str, Enum):
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    ESCALATED = "ESCALATED"
    NEEDS_INFO = "NEEDS_INFO"


class Reason(str, Enum):
    DAMAGED = "damaged"
    DEFECTIVE = "defective"
    WRONG_ITEM = "wrong_item"
    NOT_AS_DESCRIBED = "not_as_described"
    NOT_RECEIVED = "not_received"
    CHANGE_OF_MIND = "change_of_mind"
    OTHER = "other"
    UNCLEAR = "unclear"


QUALITY_REASONS = {Reason.DAMAGED, Reason.DEFECTIVE, Reason.WRONG_ITEM, Reason.NOT_AS_DESCRIBED}

# Policy constants (mirrors refund_policy.md).
QUALITY_WINDOW_DAYS = 30
CHANGE_OF_MIND_WINDOW_DAYS = 14
HIGH_VALUE_THRESHOLD = 500.00
TRANSIT_GRACE_DAYS = 10
REFUND_FREQUENCY_LIMIT = 3
REFUND_FREQUENCY_WINDOW_DAYS = 90
MIN_CLASSIFICATION_CONFIDENCE = 0.5

RULE_TITLES = {
    "R-01": "Cancelled order",
    "R-02": "Already refunded",
    "R-03": "Not yet shipped",
    "R-04": "Suspicious or manipulative request",
    "R-05": "Account risk flag",
    "R-06": "Refund frequency",
    "R-07": "Unclear reason",
    "R-08": "Not received",
    "R-09": "Final sale",
    "R-10": "Refund window",
    "R-11": "High-value refund",
    "R-12": "Amount mismatch",
    "R-13": "Eligible",
}


@dataclass
class RuleHit:
    code: str
    outcome: str  # pass | deny | escalate | needs_info | approve | info
    detail: str

    def as_dict(self) -> dict:
        return {"code": self.code, "title": RULE_TITLES[self.code], "outcome": self.outcome, "detail": self.detail}


@dataclass
class Classification:
    """What the AI layer extracted from the customer's message (all untrusted)."""

    reason: Reason
    item_skus: list[str] = field(default_factory=list)
    requested_amount: float | None = None
    confidence: float = 1.0


@dataclass
class PolicyResult:
    decision: Decision
    refund_amount: float
    rules: list[RuleHit]
    affected_items: list[OrderItem]

    @property
    def deciding_rule(self) -> RuleHit:
        return self.rules[-1]


def _aware(dt: datetime) -> datetime:
    # SQLite drops tzinfo; treat naive datetimes as UTC.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _days_since(dt: datetime, now: datetime) -> int:
    return (now - _aware(dt)).days


def recent_refund_count(customer: Customer, now: datetime, exclude_order_id: str | None = None) -> int:
    count = 0
    for o in customer.orders:
        if o.id == exclude_order_id or o.refund_status == "none":
            continue
        if _days_since(o.placed_at, now) <= REFUND_FREQUENCY_WINDOW_DAYS:
            count += 1
    return count


def evaluate(
    *,
    customer: Customer,
    order: Order,
    classification: Classification,
    security_flags: list[str],
    now: datetime | None = None,
) -> PolicyResult:
    now = now or datetime.now(timezone.utc)
    rules: list[RuleHit] = []

    def finish(decision: Decision, amount: float = 0.0, items: list[OrderItem] | None = None) -> PolicyResult:
        return PolicyResult(decision, round(amount, 2), rules, items or [])

    # Items the request concerns. SKUs come from the AI, so keep only ones that
    # really belong to this order; fall back to the whole order.
    by_sku = {i.sku: i for i in order.items}
    affected = [by_sku[s] for s in dict.fromkeys(classification.item_skus) if s in by_sku] or list(order.items)
    scope = "whole order" if len(affected) == len(order.items) else ", ".join(i.name for i in affected)
    remaining_balance = round(order.total - order.refunded_amount, 2)

    # --- Order state -------------------------------------------------------
    if order.status == "cancelled":
        rules.append(RuleHit("R-01", "deny", f"Order {order.id} was cancelled and never charged."))
        return finish(Decision.DENIED)

    if order.refund_status == "full" or remaining_balance <= 0:
        rules.append(RuleHit("R-02", "deny", f"Order {order.id} was already refunded (${order.refunded_amount:.2f})."))
        return finish(Decision.DENIED)
    if order.refund_status == "partial":
        rules.append(RuleHit("R-02", "info", f"Partially refunded; remaining balance ${remaining_balance:.2f}."))

    # --- Trust and safety ----------------------------------------------------
    if security_flags:
        rules.append(RuleHit("R-04", "escalate", "Flagged by safeguards: " + "; ".join(security_flags)))
        return finish(Decision.ESCALATED, 0.0, affected)

    if customer.risk_flag:
        rules.append(RuleHit("R-05", "escalate", "Account is flagged by the risk team."))
        return finish(Decision.ESCALATED, 0.0, affected)

    n_recent = recent_refund_count(customer, now, exclude_order_id=order.id)
    if n_recent >= REFUND_FREQUENCY_LIMIT:
        rules.append(
            RuleHit("R-06", "escalate", f"{n_recent} refunds in the last {REFUND_FREQUENCY_WINDOW_DAYS} days (limit {REFUND_FREQUENCY_LIMIT}).")
        )
        return finish(Decision.ESCALATED, 0.0, affected)

    # --- Reason ----------------------------------------------------------------
    reason = classification.reason
    if reason == Reason.UNCLEAR:
        rules.append(RuleHit("R-07", "needs_info", "Could not determine why a refund is requested."))
        return finish(Decision.NEEDS_INFO)
    if classification.confidence < MIN_CLASSIFICATION_CONFIDENCE:
        rules.append(RuleHit("R-07", "escalate", f"Low classification confidence ({classification.confidence:.2f}); a human should read it."))
        return finish(Decision.ESCALATED, 0.0, affected)
    if reason == Reason.OTHER:
        rules.append(RuleHit("R-07", "escalate", "Reason does not match a policy category."))
        return finish(Decision.ESCALATED, 0.0, affected)

    # --- Not shipped yet: cancellation --------------------------------------
    if order.status == "processing":
        rules.append(RuleHit("R-03", "pass", "Order has not shipped; it can be cancelled for a full refund."))
        return _amount_checks(rules, remaining_balance, order.items, classification, finish, amount_override=remaining_balance)

    # --- Not received ----------------------------------------------------------
    if reason == Reason.NOT_RECEIVED:
        if order.status == "shipped":
            age = _days_since(order.placed_at, now)
            if age <= TRANSIT_GRACE_DAYS:
                rules.append(RuleHit("R-08", "deny", f"Order is in transit ({age} days since order, grace period {TRANSIT_GRACE_DAYS})."))
                return finish(Decision.DENIED)
            rules.append(RuleHit("R-08", "escalate", f"In transit for {age} days; needs a carrier investigation."))
            return finish(Decision.ESCALATED, 0.0, affected)
        rules.append(RuleHit("R-08", "escalate", "Carrier marked the order delivered but the customer reports non-receipt."))
        return finish(Decision.ESCALATED, 0.0, affected)

    if order.status != "delivered" or order.delivered_at is None:
        rules.append(RuleHit("R-08", "deny", f"Order status is '{order.status}'; it has not been delivered yet."))
        return finish(Decision.DENIED)

    # --- Per-item eligibility (final sale + window) ---------------------------
    days = _days_since(order.delivered_at, now)
    window = QUALITY_WINDOW_DAYS if reason in QUALITY_REASONS else CHANGE_OF_MIND_WINDOW_DAYS
    eligible: list[OrderItem] = []
    final_sale_claims: list[OrderItem] = []
    for item in affected:
        if item.final_sale:
            if reason in QUALITY_REASONS:
                final_sale_claims.append(item)
            else:
                rules.append(RuleHit("R-09", "deny", f"'{item.name}' is final sale."))
            continue
        eligible.append(item)

    if final_sale_claims:
        names = ", ".join(i.name for i in final_sale_claims)
        rules.append(RuleHit("R-09", "escalate", f"Final-sale item(s) reported {reason.value.replace('_', ' ')}: {names}. Needs human verification."))
        return finish(Decision.ESCALATED, 0.0, affected)

    if not eligible:  # every affected item was final sale (R-09 deny hits recorded above)
        return finish(Decision.DENIED)

    if days > window:
        rules.append(RuleHit("R-10", "deny", f"Delivered {days} days ago; the {reason.value.replace('_', ' ')} window is {window} days."))
        return finish(Decision.DENIED)
    rules.append(RuleHit("R-10", "pass", f"Delivered {days} days ago; within the {window}-day window. Scope: {scope}."))

    amount = min(sum(i.line_total for i in eligible), remaining_balance)
    return _amount_checks(rules, amount, eligible, classification, finish)


def _amount_checks(rules, amount, items, classification, finish, amount_override=None) -> PolicyResult:
    amount = round(amount_override if amount_override is not None else amount, 2)
    requested = classification.requested_amount
    if requested is not None and requested > amount + 0.01:
        rules.append(RuleHit("R-12", "escalate", f"Customer asked for ${requested:.2f}; eligible value is ${amount:.2f}."))
        return finish(Decision.ESCALATED, amount, items)
    if amount > HIGH_VALUE_THRESHOLD:
        rules.append(RuleHit("R-11", "escalate", f"Refund of ${amount:.2f} exceeds the ${HIGH_VALUE_THRESHOLD:.0f} auto-approval limit."))
        return finish(Decision.ESCALATED, amount, items)
    rules.append(RuleHit("R-13", "approve", f"Eligible for a refund of ${amount:.2f}."))
    return finish(Decision.APPROVED, amount, items)
