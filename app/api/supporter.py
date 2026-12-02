"""Wspierajacy: status urzadzenia, kody, przypinanie urzadzen i platnosc.

- `GET /supporter` wola apka, gdy otwiera Ustawienia. `enabled=false` (SUPPORTER_ENABLED)
  znaczy: nie pokazuj ekranu; SUPPORTER_PREVIEW_DEVICES wlacza go wybranym urzadzeniom przed
  startem. Kody i przypinanie dzialaja niezaleznie od przelacznika.
- Platnosc: apka prosi o `POST /supporter/checkout`, dostaje adres strony operatora i otwiera
  go w przegladarce. Operator potwierdza platnosc powiadomieniem na `/supporter/ipn/...`
  (bez klucza API, uwierzytelnia je podpis HMAC), a apka odpytuje `GET /supporter`.
- Klucz API jest w publicznym APK i device id wybiera klient, stad limity prob na
  urzadzenie i wspolne (zgadywanie kodow, zasypywanie operatora fakturami).
- Endpointy `/supporter/admin/*` wymagaja klucza z ADMIN_API_KEYS.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.device import LEGACY_DEVICE, get_device_id
from app.auth import require_admin_key, require_api_key
from app.config import get_settings
from app.db import get_session, session_scope
from app.models.supporter import Supporter, SupporterCode, SupporterPayment
from app.supporter import nowpayments, service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/supporter", tags=["supporter"], dependencies=[Depends(require_api_key)])
ipn_router = APIRouter(prefix="/supporter/ipn", tags=["supporter"])

_ERROR_STATUS = {
    "invalid": status.HTTP_404_NOT_FOUND,
    "not_supporter": status.HTTP_404_NOT_FOUND,
    "expired": status.HTTP_410_GONE,
    "used": status.HTTP_409_CONFLICT,
    "already": status.HTTP_409_CONFLICT,
    "limit": status.HTTP_409_CONFLICT,
    "retry": status.HTTP_503_SERVICE_UNAVAILABLE,
}

# (limit na urzadzenie, limit wspolny) na godzine.
_LIMITS = {"redeem": (10, 300), "link": (10, 300), "checkout": (6, 120)}
_WINDOW_SEC = 3600
_lock = threading.Lock()
_events: dict[tuple[str, str], deque[float]] = {}


def _allow(key: tuple[str, str], limit: int, now: float) -> bool:
    q = _events.setdefault(key, deque())
    while q and q[0] < now - _WINDOW_SEC:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def _check_rate(action: str, device_id: str) -> None:
    per_device, shared = _LIMITS[action]
    now = time.time()
    with _lock:
        if len(_events) > 20_000:
            _events.clear()
        ok = _allow((action, f"dev:{device_id}"), per_device, now) and _allow((action, "*"), shared, now)
    if not ok:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts, try again later.")


def _require_device(device_id: str) -> str:
    if device_id == LEGACY_DEVICE:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "device id required")
    return device_id


def _fail(e: service.SupporterError) -> HTTPException:
    return HTTPException(_ERROR_STATUS.get(e.kind, status.HTTP_400_BAD_REQUEST), e.detail)


class PlanOut(BaseModel):
    id: str
    usd: float
    days: int | None


class StatusOut(BaseModel):
    enabled: bool
    active: bool
    lifetime: bool
    until: datetime | None
    devices: int
    max_devices: int
    plans: list[PlanOut]
    checkout: bool
    perks: list[str]


class RedeemIn(BaseModel):
    code: str = Field(min_length=1, max_length=64)


class LinkIn(BaseModel):
    source_device: str = Field(min_length=1, max_length=64)


class CheckoutIn(BaseModel):
    plan: str = Field(min_length=1, max_length=16)


class CheckoutOut(BaseModel):
    payment_id: uuid.UUID
    url: str


class PaymentOut(BaseModel):
    status: str
    granted: bool


@router.get("", response_model=StatusOut)
def supporter_status(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> dict[str, Any]:
    return service.status(session, None if device_id == LEGACY_DEVICE else device_id)


@router.post("/redeem", response_model=StatusOut)
def redeem_code(
    payload: RedeemIn,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> dict[str, Any]:
    _require_device(device_id)
    _check_rate("redeem", device_id)
    try:
        service.redeem(session, device_id, payload.code)
    except service.SupporterError as e:
        raise _fail(e) from e
    session.commit()
    return service.status(session, device_id)


@router.post("/link", response_model=StatusOut)
def link_device(
    payload: LinkIn,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> dict[str, Any]:
    _require_device(device_id)
    _check_rate("link", device_id)
    try:
        service.link_device(session, device_id, payload.source_device)
    except service.SupporterError as e:
        raise _fail(e) from e
    session.commit()
    return service.status(session, device_id)


@router.post("/checkout", response_model=CheckoutOut)
def checkout(
    payload: CheckoutIn,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> CheckoutOut:
    _require_device(device_id)
    settings = get_settings()
    if not service.checkout_available():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Payments are not available yet.")
    plan = service.plan_by_id(payload.plan)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This plan is not available.")
    _check_rate("checkout", device_id)
    payment = service.create_payment(session, device_id, plan, nowpayments.PROVIDER)
    # Wiersz ma istniec, zanim operator odesle powiadomienie (potrafi przyjsc w sekundy).
    session.commit()
    base = settings.backend_public_url.rstrip("/")
    back = settings.supporter_return_url or "https://goon-foss.org/"
    label = "lifetime" if plan.days is None else f"{plan.days} days"
    try:
        ref, url = nowpayments.create_invoice(
            api_key=settings.nowpayments_api_key,
            amount_usd=str(plan.usd),
            order_id=str(payment.id),
            description=f"Goon supporter, {label}",
            ipn_url=f"{base}/supporter/ipn/{nowpayments.PROVIDER}",
            success_url=back,
            cancel_url=back,
        )
    except nowpayments.ProviderError as e:
        log.warning("supporter checkout: operator odmowil (%s)", e)
        payment.status = "provider_error"
        session.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Payment provider is not responding.") from e
    payment.provider_ref = ref[:64] or None
    payment.status = "waiting"
    session.commit()
    return CheckoutOut(payment_id=payment.id, url=url)


@router.get("/payments/{payment_id}", response_model=PaymentOut)
def payment_status(
    payment_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> PaymentOut:
    row = session.get(SupporterPayment, payment_id)
    if row is None or row.device_id != device_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such payment")
    return PaymentOut(status=row.status, granted=row.granted_at is not None)


def _process_ipn(raw: bytes, signature: str | None) -> tuple[int, str]:
    settings = get_settings()
    if not nowpayments.verify_signature(raw, signature, settings.nowpayments_ipn_secret):
        return status.HTTP_401_UNAUTHORIZED, "bad signature"
    try:
        body = json.loads(raw)
        payment_id = uuid.UUID(str(body.get("order_id")))
    except (ValueError, TypeError, AttributeError):
        return status.HTTP_400_BAD_REQUEST, "bad payload"
    with session_scope() as session:
        row, granted = service.apply_payment_update(
            session,
            payment_id,
            provider_status=str(body.get("payment_status") or ""),
            provider_ref=str(body.get("invoice_id") or body.get("payment_id") or "") or None,
            pay_currency=body.get("pay_currency"),
            price_amount=body.get("price_amount"),
            price_currency=body.get("price_currency"),
            raw=body,
        )
        if row is None:
            # 200, zeby operator nie ponawial w nieskonczonosc powiadomien o obcym zamowieniu.
            log.warning("supporter ipn: nieznane zamowienie %s", payment_id)
            return status.HTTP_200_OK, "unknown order"
        log.info("supporter ipn: %s status=%s granted=%s", payment_id, row.status, granted)
    return status.HTTP_200_OK, "ok"


@ipn_router.post("/nowpayments", include_in_schema=False)
async def nowpayments_ipn(
    request: Request,
    x_nowpayments_sig: Annotated[str | None, Header(alias="x-nowpayments-sig")] = None,
) -> dict[str, str]:
    raw = await request.body()
    if len(raw) > 64_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "too large")
    code, detail = await run_in_threadpool(_process_ipn, raw, x_nowpayments_sig)
    if code != status.HTTP_200_OK:
        raise HTTPException(code, detail)
    return {"status": detail}


class MintIn(BaseModel):
    count: int = Field(default=1, ge=1, le=500)
    days: int | None = Field(default=365, ge=1, le=36500)
    """Puste = kod dozywotni."""
    max_uses: int = Field(default=1, ge=1, le=100_000)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    note: str | None = Field(default=None, max_length=200)


@router.post("/admin/codes", dependencies=[Depends(require_admin_key)])
def admin_mint_codes(
    payload: MintIn,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, list[str]]:
    expires_at = (
        datetime.now(UTC) + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days
        else None
    )
    codes = service.mint_codes(
        session,
        count=payload.count,
        days=payload.days,
        max_uses=payload.max_uses,
        expires_at=expires_at,
        note=payload.note,
    )
    session.commit()
    return {"codes": codes}


@router.get("/admin/summary", dependencies=[Depends(require_admin_key)])
def admin_summary(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    now = datetime.now(UTC)
    active = session.scalar(
        select(func.count())
        .select_from(Supporter)
        .where((Supporter.lifetime.is_(True)) | (Supporter.until > now))
    )
    lifetime = session.scalar(
        select(func.count()).select_from(Supporter).where(Supporter.lifetime.is_(True))
    )
    payments = dict(
        session.execute(
            select(SupporterPayment.status, func.count()).group_by(SupporterPayment.status)
        ).all()
    )
    paid_usd = session.scalar(
        select(func.coalesce(func.sum(SupporterPayment.amount_usd), 0)).where(
            SupporterPayment.granted_at.is_not(None)
        )
    )
    codes_total, codes_used = session.execute(
        select(func.count(), func.coalesce(func.sum(SupporterCode.used), 0))
    ).one()
    return {
        "active": int(active or 0),
        "lifetime": int(lifetime or 0),
        "payments": {str(k): int(v) for k, v in payments.items()},
        "paid_usd": float(paid_usd or 0),
        "codes": {"total": int(codes_total or 0), "redemptions": int(codes_used or 0)},
    }
