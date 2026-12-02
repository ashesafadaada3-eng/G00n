"""Samosprawdzenie sciezek SQL wspierajacych na zywej bazie, na urzadzeniach testowych.

Tworzy kody i czlonkostwa z przedrostkiem `selftest-`, sprawdza zachowanie i sprzata po sobie
(takze po bledzie). Nie dotyka prawdziwych urzadzen. W kontenerze api:

    python scripts/supporter_selftest.py
"""
from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from app.config import get_settings
from app.db import session_scope
from app.models.supporter import (
    Supporter,
    SupporterCode,
    SupporterDevice,
    SupporterPayment,
    SupporterRedemption,
)
from app.supporter import service

TAG = f"selftest-{uuid.uuid4().hex[:8]}"
A, B, C, D, E = (f"{TAG}-{x}" for x in "abcde")
failures: list[str] = []


def check(name: str, cond: bool) -> None:
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        failures.append(name)


def expect_error(name: str, kind: str, fn) -> None:
    try:
        with session_scope() as s:
            fn(s)
        check(f"{name} (oczekiwany blad {kind})", False)
    except service.SupporterError as e:
        check(f"{name} -> {e.kind}", e.kind == kind)


def cleanup() -> None:
    with session_scope() as s:
        ids = s.scalars(
            select(SupporterDevice.supporter_id).where(SupporterDevice.device_id.like(f"{TAG}%"))
        ).all()
        s.execute(delete(SupporterPayment).where(SupporterPayment.device_id.like(f"{TAG}%")))
        s.execute(delete(SupporterRedemption).where(SupporterRedemption.device_id.like(f"{TAG}%")))
        s.execute(delete(SupporterCode).where(SupporterCode.note == TAG))
        s.execute(delete(SupporterDevice).where(SupporterDevice.device_id.like(f"{TAG}%")))
        if ids:
            s.execute(delete(Supporter).where(Supporter.id.in_(ids)))


def main() -> int:
    now = datetime.now(UTC)
    limit = get_settings().supporter_max_devices
    try:
        with session_scope() as s:
            check("urzadzenie bez statusu", service.status(s, A)["active"] is False)
            one, multi = service.mint_codes(s, count=2, days=30, max_uses=1, note=TAG)
            life = service.mint_codes(s, count=1, days=None, max_uses=2, note=TAG)[0]
            old = service.mint_codes(
                s, count=1, days=30, expires_at=now - timedelta(days=1), note=TAG
            )[0]

        with session_scope() as s:
            service.redeem(s, A, one.lower().replace("-", " "))
        with session_scope() as s:
            st = service.status(s, A)
            check("kod daje status na 30 dni", st["active"] and not st["lifetime"])
            check("koniec okresu za ok. 30 dni", abs((st["until"] - now).days - 30) <= 1)
            check("perki tylko dla aktywnych", st["perks"] == service.PERKS)

        expect_error("ten sam kod drugi raz, inne urzadzenie", "used", lambda s: service.redeem(s, B, one))
        expect_error("kod przeterminowany", "expired", lambda s: service.redeem(s, B, old))
        expect_error("kod nieistniejacy", "invalid", lambda s: service.redeem(s, B, "ZZZZ-ZZZZ-ZZZZ"))

        with session_scope() as s:
            service.redeem(s, A, multi)
        with session_scope() as s:
            st = service.status(s, A)
            check("drugi kod doklada 30 dni", abs((st["until"] - now).days - 60) <= 1)

        with session_scope() as s:
            service.redeem(s, A, life)
        with session_scope() as s:
            st = service.status(s, A)
            check("kod dozywotni", st["lifetime"] and st["until"] is None)
        expect_error("kod wielorazowy drugi raz na tym samym czlonkostwie", "already", lambda s: service.redeem(s, A, life))

        with session_scope() as s:
            service.link_device(s, B, A)
        with session_scope() as s:
            check("przypiete urzadzenie ma status", service.status(s, B)["active"])
            check("licznik urzadzen = 2", service.status(s, A)["devices"] == 2)
        expect_error("przypiecie do urzadzenia bez statusu", "not_supporter", lambda s: service.link_device(s, C, E))
        with session_scope() as s:
            for dev in (C, D)[: max(0, limit - 2)]:
                service.link_device(s, dev, A)
        expect_error("ponad limit urzadzen", "limit", lambda s: service.link_device(s, E, A))
        with session_scope() as s:
            link = s.get(SupporterDevice, B)
            link.linked_at = now - timedelta(days=service.RELINK_AFTER_DAYS + 1)
        with session_scope() as s:
            service.link_device(s, E, A)
        with session_scope() as s:
            check("stare przypiecie ustepuje nowemu", service.status(s, E)["active"])
            check("wypchniete urzadzenie traci status", not service.status(s, B)["active"])

        plan = service.plan_by_id("year") or service.plans()[0]
        with session_scope() as s:
            pay = service.create_payment(s, D + "-pay", plan, "selftest")
            pid = pay.id
        common = dict(provider_ref="inv-1", pay_currency="ltc", price_currency="usd", raw={"t": 1})
        with session_scope() as s:
            _, granted = service.apply_payment_update(
                s, pid, provider_status="waiting", price_amount=str(plan.usd), **common
            )
            check("oczekujaca platnosc nie daje statusu", not granted)
        with session_scope() as s:
            _, granted = service.apply_payment_update(
                s, pid, provider_status="finished", price_amount=str(plan.usd), **common
            )
            check("oplacona platnosc daje status", granted)
        with session_scope() as s:
            _, granted = service.apply_payment_update(
                s, pid, provider_status="finished", price_amount=str(plan.usd), **common
            )
            st = service.status(s, D + "-pay")
            check("powtorzone powiadomienie nie dolicza drugi raz", not granted)
            check("status po platnosci", st["active"] and abs((st["until"] - now).days - (plan.days or 0)) <= 1)
        with session_scope() as s:
            cheap = service.create_payment(s, D + "-cheap", plan, "selftest")
            cid = cheap.id
        with session_scope() as s:
            row, granted = service.apply_payment_update(
                s, cid, provider_status="finished", price_amount="0.5", **common
            )
            check("za niska kwota nie daje statusu", not granted and row.status == "amount_mismatch")
        with session_scope() as s:
            row, granted = service.apply_payment_update(
                s, uuid.uuid4(), provider_status="finished", price_amount="99", **common
            )
            check("nieznane zamowienie", row is None and not granted)
    finally:
        cleanup()
    with session_scope() as s:
        left = s.scalars(select(SupporterDevice.device_id).where(SupporterDevice.device_id.like(f"{TAG}%"))).all()
        check("posprzatane", not left)
    print("WYNIK:", "OK" if not failures else f"{len(failures)} bledow: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
