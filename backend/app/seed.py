"""Seed the mock CRM from app/data/customers.json.

Run directly with `python -m app.seed` (add `--reset` to wipe and reseed).
On startup the API seeds automatically when the customers table is empty.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Base, SessionLocal, engine
from app.models import Customer, Order, OrderItem

DATA_FILE = Path(__file__).parent / "data" / "customers.json"


def _days_ago(days: int | None, now: datetime) -> datetime | None:
    return None if days is None else now - timedelta(days=days)


def seed(db: Session, now: datetime | None = None) -> int:
    """Insert customers/orders. Returns the number of customers created."""
    now = now or datetime.now(timezone.utc)
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    created = 0
    for c in data["customers"]:
        if db.get(Customer, c["id"]):
            continue
        customer = Customer(
            id=c["id"],
            name=c["name"],
            email=c["email"].lower(),
            tier=c.get("tier", "standard"),
            joined_at=_days_ago(c["joined_days_ago"], now),
            risk_flag=c.get("risk_flag", False),
            notes=c.get("notes", ""),
        )
        for o in c["orders"]:
            items = [
                OrderItem(
                    sku=i["sku"],
                    name=i["name"],
                    category=i["category"],
                    quantity=i.get("quantity", 1),
                    unit_price=i["unit_price"],
                    final_sale=i.get("final_sale", False),
                )
                for i in o["items"]
            ]
            customer.orders.append(
                Order(
                    id=o["id"],
                    status=o["status"],
                    placed_at=_days_ago(o["placed_days_ago"], now),
                    delivered_at=_days_ago(o.get("delivered_days_ago"), now),
                    total=round(sum(i.line_total for i in items), 2),
                    refund_status=o.get("refund_status", "none"),
                    refunded_amount=o.get("refunded_amount", 0.0),
                    items=items,
                )
            )
        db.add(customer)
        created += 1
    db.commit()
    return created


def seed_if_empty() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        if db.scalar(select(Customer.id).limit(1)) is None:
            n = seed(db)
            print(f"[seed] created {n} customers")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        Base.metadata.drop_all(bind=engine)
    seed_if_empty()
