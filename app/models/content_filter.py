"""Gotowe filtry tresci per urzadzenie (przelacznik w Hidden content), np. 'lgbt'.

Co filtr chowa, liczy app/content_filters.py; tu tylko to, ktore urzadzenie go wlaczylo.
Przechodzi kodem synchronizacji (app/api/me.py).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ContentFilter(Base):
    __tablename__ = "content_filters"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
