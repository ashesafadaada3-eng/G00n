"""Wspierajacy (Supporter): czlonkostwo, jego urzadzenia, kody i platnosci.

Instancja nie ma kont, wiec czlonkostwo wisi na urzadzeniach (`device_id` z naglowka
`X-Device-Id`): jedno czlonkostwo, kilka urzadzen. Status daje kod albo oplacona platnosc.
Bez danych osobowych: nie ma maila ani nazwiska, jest identyfikator urzadzenia i numer
platnosci u operatora. Logika: app/supporter/service.py, API: app/api/supporter.py.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Supporter(Base):
    """Jedno czlonkostwo. `lifetime` albo `until` w przyszlosci = aktywne."""

    __tablename__ = "supporters"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lifetime: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SupporterDevice(Base):
    """Urzadzenie przypiete do czlonkostwa. Urzadzenie nalezy najwyzej do jednego."""

    __tablename__ = "supporter_devices"
    __table_args__ = (Index("ix_supporter_devices_supporter", "supporter_id"),)

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    supporter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("supporters.id", ondelete="CASCADE"), nullable=False
    )
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SupporterCode(Base):
    """Kod do wpisania w apce. `code` trzymany bez myslnikow, wielkimi literami.
    `days` puste = dozywotnio."""

    __tablename__ = "supporter_codes"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    used: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SupporterRedemption(Base):
    """Kto wykorzystal kod. Jedno czlonkostwo nie uzyje tego samego kodu dwa razy."""

    __tablename__ = "supporter_redemptions"
    __table_args__ = (
        UniqueConstraint("code", "supporter_id", name="uq_supporter_redemptions_code_supporter"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(
        String(32), ForeignKey("supporter_codes.code", ondelete="CASCADE"), nullable=False
    )
    supporter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("supporters.id", ondelete="CASCADE"), nullable=False
    )
    device_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SupporterPayment(Base):
    """Platnosc u operatora. `granted_at` ustawiane raz, gdy platnosc dala status
    (powiadomienia operatora przychodza wielokrotnie)."""

    __tablename__ = "supporter_payments"
    __table_args__ = (
        Index("ix_supporter_payments_device", "device_id", "created_at"),
        Index("ix_supporter_payments_provider_ref", "provider", "provider_ref"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False)
    plan: Mapped[str] = mapped_column(String(16), nullable=False)
    # Czas kupiony w chwili zakupu (puste = dozywotnio); zmiana planow w ustawieniach
    # nie zmienia tego, co ktos juz oplacil.
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="created")
    pay_currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
