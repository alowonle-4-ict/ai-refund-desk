"""ORM models: the mock CRM (customers, orders, items) and the refund request log."""

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)  # e.g. CUST-001
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    tier: Mapped[str] = mapped_column(String(20), default="standard")  # standard | gold | vip
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set by the risk team; any refund from a flagged account goes to a human.
    risk_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(Text, default="")

    orders: Mapped[list["Order"]] = relationship(back_populates="customer", order_by="Order.placed_at.desc()")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)  # e.g. ORD-1001
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    # processing | shipped | delivered | cancelled
    status: Mapped[str] = mapped_column(String(20))
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total: Mapped[float] = mapped_column(Float)
    # none | partial | full — refunds already issued against this order
    refund_status: Mapped[str] = mapped_column(String(20), default="none")
    refunded_amount: Mapped[float] = mapped_column(Float, default=0.0)

    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    sku: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[float] = mapped_column(Float)
    final_sale: Mapped[bool] = mapped_column(Boolean, default=False)

    order: Mapped[Order] = relationship(back_populates="items")

    @property
    def line_total(self) -> float:
        return round(self.unit_price * self.quantity, 2)


class RefundRequest(Base):
    """One customer refund request and everything the system did with it."""

    __tablename__ = "refund_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    customer_message: Mapped[str] = mapped_column(Text)

    # APPROVED | DENIED | ESCALATED | NEEDS_INFO
    decision: Mapped[str] = mapped_column(String(20), index=True)
    refund_amount: Mapped[float] = mapped_column(Float, default=0.0)
    reason_category: Mapped[str] = mapped_column(String(40), default="unknown")
    rules_triggered: Mapped[list] = mapped_column(JSON, default=list)
    risk_flags: Mapped[list] = mapped_column(JSON, default=list)
    ai_summary: Mapped[str] = mapped_column(Text, default="")
    ai_extraction: Mapped[dict] = mapped_column(JSON, default=dict)
    customer_reply: Mapped[str] = mapped_column(Text, default="")
    # Ordered list of pipeline steps: {"step", "detail", "at"}
    audit_log: Mapped[list] = mapped_column(JSON, default=list)
    llm_provider: Mapped[str] = mapped_column(String(40), default="mock")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)

    # Human review of escalations.
    review_status: Mapped[str] = mapped_column(String(20), default="none")  # none | pending | resolved
    reviewed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    final_decision: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
