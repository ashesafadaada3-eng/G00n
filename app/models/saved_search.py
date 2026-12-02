"""Saved searches, zapisane słowa kluczowe per urządzenie.

User-report mobilism: sceny bywają słabo opisane, więc potrzeba dodatkowych strategii
wyszukiwania, zapisywanie często używanych zapytań. Scope per device_id (X-Device-Id),
jak reszta stanu usera. Unikat (device_id, query) → ten sam zapis idempotentny.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SavedSearch(Base):
    __tablename__ = "saved_searches"
    __table_args__ = (
        UniqueConstraint("device_id", "query", name="uq_saved_searches_device_query"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    query: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
