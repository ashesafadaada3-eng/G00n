"""Logika wspierajacych: plany, kody, czlonkostwo na urzadzeniach, zaliczanie platnosci.

Funkcje biora sesje z zewnatrz i nie robia commit, zeby wolajacy (endpoint, skrypt,
powiadomienie operatora platnosci) sam zamykal transakcje. Blokady `FOR UPDATE` na wierszu
kodu i czlonkostwa pilnuja podwojnego tapniecia i powtorzonych powiadomien.
"""
from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.supporter import (
    Supporter,
    SupporterCode,
    SupporterDevice,
    SupporterPayment,
    SupporterRedemption,
)

# Bez znakow, ktore myla sie przy przepisywaniu: I, L, O, U, 0, 1.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
CODE_LEN = 12
# Co aktywny status wlacza w apce. Apka zna te nazwy; nowa pozycja tutaj nic nie psuje
# w starszych paczkach.
PERKS = ["badge", "vote", "early_access", "instant_play"]
# Pelne czlonkostwo: najstarsze przypiecie mozna podmienic dopiero po tylu dniach, zeby
# jeden kod synchronizacji nie obslugiwal dowolnej liczby telefonow.
RELINK_AFTER_DAYS = 30
# Statusy operatora, po ktorych platnosc daje status (srodki potwierdzone w lancuchu).
GRANT_STATUSES = frozenset({"confirmed", "sending", "finished"})


class SupporterError(Exception):
    """Blad do pokazania uzytkownikowi. `kind` mapuje sie na kod HTTP w API."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class Plan:
    id: str
    usd: Decimal
    days: int | None  # None = dozywotnio


def plans() -> list[Plan]:
    """Plany z ustawien. Cena 0 wylacza plan."""
    s = get_settings()
    raw = [
        ("year", s.supporter_year_usd, 365),
        ("year_plus", s.supporter_year_plus_usd, 365),
        ("lifetime", s.supporter_lifetime_usd, None),
    ]
    return [Plan(pid, Decimal(str(usd)), days) for pid, usd, days in raw if usd and usd > 0]


def plan_by_id(plan_id: str) -> Plan | None:
    return next((p for p in plans() if p.id == plan_id), None)


def normalize_code(raw: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())[:32]


def format_code(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))


def extend_until(current: datetime | None, days: int, now: datetime) -> datetime:
    """Doklada czas do konca obecnego okresu, a po wygasnieciu liczy od teraz."""
    base = current if current and current > now else now
    return base + timedelta(days=days)


def is_active(lifetime: bool, until: datetime | None, now: datetime) -> bool:
    return bool(lifetime or (until is not None and until > now))


def membership(session: Session, device_id: str, *, lock: bool = False) -> Supporter | None:
    stmt = (
        select(Supporter)
        .join(SupporterDevice, SupporterDevice.supporter_id == Supporter.id)
        .where(SupporterDevice.device_id == device_id)
    )
    if lock:
        stmt = stmt.with_for_update(of=Supporter)
    return session.scalars(stmt).first()


def device_count(session: Session, supporter_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(SupporterDevice)
            .where(SupporterDevice.supporter_id == supporter_id)
        )
        or 0
    )


def status(session: Session, device_id: str | None) -> dict[str, Any]:
    s = get_settings()
    now = datetime.now(UTC)
    row = membership(session, device_id) if device_id else None
    active = bool(row and is_active(row.lifetime, row.until, now))
    return {
        "enabled": s.supporter_enabled or (device_id in s.supporter_preview_devices),
        "active": active,
        "lifetime": bool(row and row.lifetime),
        "until": row.until if (row and active and not row.lifetime) else None,
        "devices": device_count(session, row.id) if row else 0,
        "max_devices": s.supporter_max_devices,
        "plans": [{"id": p.id, "usd": float(p.usd), "days": p.days} for p in plans()],
        "checkout": checkout_available(),
        "perks": list(PERKS) if active else [],
    }


def checkout_available() -> bool:
    s = get_settings()
    return bool(s.nowpayments_api_key and s.nowpayments_ipn_secret and s.backend_public_url)


def grant(session: Session, device_id: str, *, days: int | None, note: str | None = None) -> Supporter:
    """Daje albo przedluza status urzadzeniu. `days=None` to dozywotnio."""
    now = datetime.now(UTC)
    row = membership(session, device_id, lock=True)
    if row is None:
        row = Supporter(id=uuid.uuid4(), note=note)
        session.add(row)
        session.flush()
        linked = session.execute(
            pg_insert(SupporterDevice)
            .values(device_id=device_id, supporter_id=row.id)
            .on_conflict_do_nothing(index_elements=["device_id"])
        )
        if not linked.rowcount:
            # Drugie zadanie w tej samej chwili przypielo to urzadzenie: bierzemy tamto.
            session.delete(row)
            session.flush()
            row = membership(session, device_id, lock=True)
            if row is None:  # pragma: no cover - przypiecie zniklo miedzy zapytaniami
                raise SupporterError("retry", "Please try again.")
    if days is None:
        row.lifetime = True
    else:
        row.until = extend_until(row.until, days, now)
    session.flush()
    return row


def redeem(session: Session, device_id: str, raw_code: str) -> Supporter:
    code = normalize_code(raw_code)
    if len(code) < 8:
        raise SupporterError("invalid", "This code is not valid.")
    row = session.scalars(
        select(SupporterCode).where(SupporterCode.code == code).with_for_update()
    ).first()
    now = datetime.now(UTC)
    if row is None:
        raise SupporterError("invalid", "This code is not valid.")
    if row.expires_at is not None and row.expires_at <= now:
        raise SupporterError("expired", "This code has expired.")
    if row.used >= row.max_uses:
        raise SupporterError("used", "This code has already been used.")
    member = membership(session, device_id, lock=True)
    if member is not None:
        dup = session.scalar(
            select(SupporterRedemption.id).where(
                SupporterRedemption.code == code, SupporterRedemption.supporter_id == member.id
            )
        )
        if dup is not None:
            raise SupporterError("already", "You have already used this code.")
    member = grant(session, device_id, days=row.days)
    row.used += 1
    session.add(
        SupporterRedemption(id=uuid.uuid4(), code=code, supporter_id=member.id, device_id=device_id)
    )
    session.flush()
    return member


def link_device(session: Session, device_id: str, source_device: str) -> Supporter:
    """Przypina wolajace urzadzenie do czlonkostwa urzadzenia zrodlowego (to samo, ktorego
    kod synchronizacji przenosi ulubione). Znajomosc identyfikatora zrodla to autoryzacja,
    tak jak w /me/import."""
    source = (source_device or "").strip()[:64]
    if not source or source == device_id:
        raise SupporterError("invalid", "This sync code is not valid.")
    now = datetime.now(UTC)
    src = membership(session, source, lock=True)
    if src is None or not is_active(src.lifetime, src.until, now):
        raise SupporterError("not_supporter", "That device has no active support.")
    mine = membership(session, device_id)
    if mine is not None:
        if mine.id == src.id:
            return src
        if is_active(mine.lifetime, mine.until, now):
            raise SupporterError("already", "This device already has active support.")
        session.execute(delete(SupporterDevice).where(SupporterDevice.device_id == device_id))
    limit = get_settings().supporter_max_devices
    if device_count(session, src.id) >= limit:
        oldest = session.scalars(
            select(SupporterDevice)
            .where(SupporterDevice.supporter_id == src.id, SupporterDevice.device_id != source)
            .order_by(SupporterDevice.linked_at)
            .limit(1)
        ).first()
        if oldest is None or oldest.linked_at > now - timedelta(days=RELINK_AFTER_DAYS):
            raise SupporterError(
                "limit", f"This support is already on {limit} devices. Try again later."
            )
        session.delete(oldest)
        session.flush()
    session.add(SupporterDevice(device_id=device_id, supporter_id=src.id))
    session.flush()
    return src


def mint_codes(
    session: Session,
    *,
    count: int,
    days: int | None,
    max_uses: int = 1,
    expires_at: datetime | None = None,
    note: str | None = None,
) -> list[str]:
    """Tworzy kody i oddaje je w postaci do pokazania (XXXX-XXXX-XXXX)."""
    out: list[str] = []
    for _ in range(count):
        code = new_code()
        session.add(
            SupporterCode(code=code, days=days, max_uses=max_uses, expires_at=expires_at, note=note)
        )
        out.append(format_code(code))
    session.flush()
    return out


def create_payment(session: Session, device_id: str, plan: Plan, provider: str) -> SupporterPayment:
    row = SupporterPayment(
        id=uuid.uuid4(),
        device_id=device_id,
        plan=plan.id,
        days=plan.days,
        amount_usd=plan.usd,
        provider=provider,
        status="created",
    )
    session.add(row)
    session.flush()
    return row


def apply_payment_update(
    session: Session,
    payment_id: uuid.UUID,
    *,
    provider_status: str,
    provider_ref: str | None,
    pay_currency: str | None,
    price_amount: Any,
    price_currency: str | None,
    raw: dict[str, Any] | None,
) -> tuple[SupporterPayment | None, bool]:
    """Zapisuje stan platnosci z powiadomienia operatora. Status daje raz, przy pierwszym
    potwierdzonym powiadomieniu, i tylko gdy kwota w USD nie jest nizsza od ceny planu
    (inaczej dalo by sie podeslac identyfikator cudzej, tanszej platnosci)."""
    row = session.scalars(
        select(SupporterPayment).where(SupporterPayment.id == payment_id).with_for_update()
    ).first()
    if row is None:
        return None, False
    row.status = (provider_status or "unknown")[:24]
    if provider_ref:
        row.provider_ref = str(provider_ref)[:64]
    if pay_currency:
        row.pay_currency = str(pay_currency)[:16]
    row.raw = raw
    granted = False
    if provider_status in GRANT_STATUSES and row.granted_at is None:
        try:
            paid = Decimal(str(price_amount))
        except (InvalidOperation, ValueError):
            paid = Decimal(0)
        if (price_currency or "").lower() == "usd" and paid >= row.amount_usd:
            grant(session, row.device_id, days=row.days)
            row.granted_at = datetime.now(UTC)
            granted = True
        else:
            row.status = "amount_mismatch"
    session.flush()
    return row, granted
