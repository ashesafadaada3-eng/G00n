"""Kody i reczna obsluga statusu wspierajacego. Odpalane w kontenerze api:

    python scripts/supporter_codes.py mint --count 5 --days 365 --note "recenzenci"
    python scripts/supporter_codes.py mint --lifetime --max-uses 1
    python scripts/supporter_codes.py list
    python scripts/supporter_codes.py grant --device <device_id> --days 30
    python scripts/supporter_codes.py status --device <device_id>
    python scripts/supporter_codes.py summary
"""
from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.db import session_scope
from app.models.supporter import Supporter, SupporterCode, SupporterPayment
from app.supporter import service


def _mint(args: argparse.Namespace) -> None:
    days = None if args.lifetime else args.days
    expires_at = datetime.now(UTC) + timedelta(days=args.expires_days) if args.expires_days else None
    with session_scope() as s:
        codes = service.mint_codes(
            s, count=args.count, days=days, max_uses=args.max_uses, expires_at=expires_at, note=args.note
        )
    for c in codes:
        print(c)


def _list(_: argparse.Namespace) -> None:
    with session_scope() as s:
        rows = s.scalars(select(SupporterCode).order_by(SupporterCode.created_at.desc()).limit(200)).all()
        for r in rows:
            span = "lifetime" if r.days is None else f"{r.days} d"
            exp = r.expires_at.date().isoformat() if r.expires_at else "-"
            print(f"{service.format_code(r.code)}  {span:9s} used {r.used}/{r.max_uses}  expires {exp}  {r.note or ''}")


def _grant(args: argparse.Namespace) -> None:
    days = None if args.lifetime else args.days
    with session_scope() as s:
        row = service.grant(s, args.device, days=days, note=args.note)
        print("lifetime" if row.lifetime else f"until {row.until}")


def _status(args: argparse.Namespace) -> None:
    with session_scope() as s:
        st = service.status(s, args.device)
    print({k: st[k] for k in ("active", "lifetime", "until", "devices", "perks")})


def _summary(_: argparse.Namespace) -> None:
    now = datetime.now(UTC)
    with session_scope() as s:
        active = s.scalar(
            select(func.count()).select_from(Supporter).where((Supporter.lifetime.is_(True)) | (Supporter.until > now))
        )
        by_status = s.execute(
            select(SupporterPayment.status, func.count(), func.sum(SupporterPayment.amount_usd)).group_by(
                SupporterPayment.status
            )
        ).all()
    print("active supporters:", active)
    for st, n, usd in by_status:
        print(f"payments {st}: {n} ({usd} USD)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mint")
    m.add_argument("--count", type=int, default=1)
    m.add_argument("--days", type=int, default=365)
    m.add_argument("--lifetime", action="store_true")
    m.add_argument("--max-uses", type=int, default=1)
    m.add_argument("--expires-days", type=int, default=None)
    m.add_argument("--note", default=None)
    m.set_defaults(fn=_mint)
    sub.add_parser("list").set_defaults(fn=_list)
    g = sub.add_parser("grant")
    g.add_argument("--device", required=True)
    g.add_argument("--days", type=int, default=365)
    g.add_argument("--lifetime", action="store_true")
    g.add_argument("--note", default=None)
    g.set_defaults(fn=_grant)
    st = sub.add_parser("status")
    st.add_argument("--device", required=True)
    st.set_defaults(fn=_status)
    sub.add_parser("summary").set_defaults(fn=_summary)
    args = ap.parse_args()
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
