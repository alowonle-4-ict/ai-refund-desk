"""Request/response schemas for the HTTP API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RefundRequestIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    order_id: str = Field(min_length=3, max_length=20, pattern=r"^[A-Za-z]{3}-\d{1,10}$")
    message: str = Field(min_length=3, max_length=4000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message must not be blank")
        return v


class RefundResponse(BaseModel):
    request_id: int
    decision: str
    refund_amount: float
    reply: str
    created_at: datetime


class ReviewIn(BaseModel):
    decision: Literal["APPROVED", "DENIED"]
    reviewer: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=1000)
    amount: float | None = Field(default=None, gt=0)


class RefundRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    customer_id: str | None
    customer_name: str | None = None
    order_id: str | None
    customer_message: str
    decision: str
    refund_amount: float
    reason_category: str
    rules_triggered: list
    risk_flags: list
    ai_summary: str
    ai_extraction: dict
    customer_reply: str
    audit_log: list
    llm_provider: str
    latency_ms: int
    review_status: str
    reviewed_by: str | None
    reviewer_note: str | None
    final_decision: str | None
    reviewed_at: datetime | None


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    name: str
    category: str
    quantity: int
    unit_price: float
    final_sale: bool


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    placed_at: datetime
    delivered_at: datetime | None
    total: float
    refund_status: str
    refunded_amount: float
    items: list[ItemOut]


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    tier: str
    risk_flag: bool
    orders: list[OrderOut]


class DemoCustomerOut(BaseModel):
    """What the demo account picker shows (stands in for a logged-in session)."""

    id: str
    name: str
    email: str
    scenario: str
    orders: list[OrderOut]


class StatsOut(BaseModel):
    total: int
    by_decision: dict[str, int]
    pending_review: int
    approved_amount: float
    flagged: int
    avg_latency_ms: int
    llm_provider: str
