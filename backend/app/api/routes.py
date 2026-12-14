"""HTTP routes. Customer-facing endpoints under /api, support endpoints under /api/admin."""

from __future__ import annotations

import hmac
import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.ai.llm import AIProvider, get_provider
from app.config import Settings, get_settings
from app.db import Base, engine, get_db
from app.models import Customer, Order, RefundRequest
from app.schemas import (
    DemoCustomerOut,
    OrderOut,
    RefundRecordOut,
    RefundRequestIn,
    RefundResponse,
    ReviewIn,
    StatsOut,
)
from app.seed import DATA_FILE, seed
from app.services.refund_service import VerificationError, process_refund_request, review_request

POLICY_FILE = Path(__file__).resolve().parent.parent / "policy" / "refund_policy.md"

router = APIRouter(prefix="/api")
admin = APIRouter(prefix="/api/admin", tags=["admin"])


@lru_cache
def _provider() -> AIProvider:
    return get_provider(get_settings())


def provider_dep() -> AIProvider:
    return _provider()


def require_admin(x_admin_token: str | None = Header(default=None), settings: Settings = Depends(get_settings)) -> None:
    if not x_admin_token or not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing admin token")


# --------------------------------------------------------------------------- customer


@router.get("/health", tags=["meta"])
def health(db: Session = Depends(get_db), provider: AIProvider = Depends(provider_dep)) -> dict:
    db.execute(select(1))
    return {"status": "ok", "llm_provider": provider.name}


@router.get("/policy", tags=["meta"])
def policy() -> dict:
    return {"markdown": POLICY_FILE.read_text(encoding="utf-8")}


@router.post("/refunds", response_model=RefundResponse, tags=["customer"])
def submit_refund(
    body: RefundRequestIn,
    db: Session = Depends(get_db),
    provider: AIProvider = Depends(provider_dep),
    settings: Settings = Depends(get_settings),
) -> RefundResponse:
    try:
        record = process_refund_request(
            db, provider, settings, email=body.email, order_id=body.order_id, message=body.message
        )
    except VerificationError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return RefundResponse(
        request_id=record.id,
        decision=record.decision,
        refund_amount=record.refund_amount if record.decision == "APPROVED" else 0.0,
        reply=record.customer_reply,
        created_at=record.created_at,
    )


@router.get("/demo/customers", response_model=list[DemoCustomerOut], tags=["customer"])
def demo_customers(db: Session = Depends(get_db)) -> list[DemoCustomerOut]:
    """Test accounts for the demo account picker (stands in for a real login)."""
    scenarios = {c["id"]: c.get("scenario", "") for c in json.loads(DATA_FILE.read_text(encoding="utf-8"))["customers"]}
    customers = db.scalars(
        select(Customer).order_by(Customer.id).options(selectinload(Customer.orders).selectinload(Order.items))
    ).all()
    return [
        DemoCustomerOut(
            id=c.id,
            name=c.name,
            email=c.email,
            scenario=scenarios.get(c.id, ""),
            orders=[OrderOut.model_validate(o) for o in c.orders],
        )
        for c in customers
    ]


# --------------------------------------------------------------------------- admin


def _to_out(r: RefundRequest, names: dict[str, str]) -> RefundRecordOut:
    out = RefundRecordOut.model_validate(r)
    out.customer_name = names.get(r.customer_id or "")
    return out


def _names(db: Session) -> dict[str, str]:
    return dict(db.execute(select(Customer.id, Customer.name)).all())


@admin.get("/requests", response_model=list[RefundRecordOut], dependencies=[Depends(require_admin)])
def list_requests(
    db: Session = Depends(get_db),
    decision: str | None = Query(default=None, pattern="^(APPROVED|DENIED|ESCALATED|NEEDS_INFO)$"),
    pending_only: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[RefundRecordOut]:
    q = select(RefundRequest).order_by(RefundRequest.created_at.desc(), RefundRequest.id.desc()).limit(limit)
    if decision:
        q = q.where(RefundRequest.decision == decision)
    if pending_only:
        q = q.where(RefundRequest.review_status == "pending")
    names = _names(db)
    return [_to_out(r, names) for r in db.scalars(q).all()]


@admin.get("/requests/{request_id}", response_model=RefundRecordOut, dependencies=[Depends(require_admin)])
def get_request(request_id: int, db: Session = Depends(get_db)) -> RefundRecordOut:
    r = db.get(RefundRequest, request_id)
    if not r:
        raise HTTPException(404, "Request not found")
    return _to_out(r, _names(db))


@admin.post("/requests/{request_id}/review", response_model=RefundRecordOut, dependencies=[Depends(require_admin)])
def review(request_id: int, body: ReviewIn, db: Session = Depends(get_db)) -> RefundRecordOut:
    r = db.get(RefundRequest, request_id)
    if not r:
        raise HTTPException(404, "Request not found")
    try:
        r = review_request(db, r, decision=body.decision, reviewer=body.reviewer, note=body.note, amount=body.amount)
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return _to_out(r, _names(db))


@admin.get("/stats", response_model=StatsOut, dependencies=[Depends(require_admin)])
def stats(db: Session = Depends(get_db), provider: AIProvider = Depends(provider_dep)) -> StatsOut:
    rows = db.execute(select(RefundRequest.decision, func.count()).group_by(RefundRequest.decision)).all()
    by_decision = {d: 0 for d in ("APPROVED", "DENIED", "ESCALATED", "NEEDS_INFO")} | {d: n for d, n in rows}
    approved = db.scalar(
        select(func.coalesce(func.sum(RefundRequest.refund_amount), 0.0)).where(
            (RefundRequest.decision == "APPROVED") | (RefundRequest.final_decision == "APPROVED")
        )
    )
    all_flags = db.scalars(select(RefundRequest.risk_flags)).all()
    return StatsOut(
        total=sum(by_decision.values()),
        by_decision=by_decision,
        pending_review=db.scalar(select(func.count()).where(RefundRequest.review_status == "pending")) or 0,
        approved_amount=round(float(approved or 0), 2),
        flagged=sum(1 for f in all_flags if f),
        avg_latency_ms=int(db.scalar(select(func.coalesce(func.avg(RefundRequest.latency_ms), 0))) or 0),
        llm_provider=provider.name,
    )


@admin.get("/customers/{customer_id}", dependencies=[Depends(require_admin)])
def customer_detail(customer_id: str, db: Session = Depends(get_db)) -> dict:
    c = db.get(Customer, customer_id)
    if not c:
        raise HTTPException(404, "Customer not found")
    return {
        "id": c.id,
        "name": c.name,
        "email": c.email,
        "tier": c.tier,
        "risk_flag": c.risk_flag,
        "notes": c.notes,
        "orders": [OrderOut.model_validate(o).model_dump() for o in c.orders],
    }


@admin.post("/reset-demo", dependencies=[Depends(require_admin)])
def reset_demo(db: Session = Depends(get_db)) -> dict:
    """Wipe all requests and restore the mock CRM to its seed state."""
    db.close()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    from app.db import SessionLocal

    with SessionLocal() as fresh:
        n = seed(fresh)
    return {"status": "reset", "customers": n}
