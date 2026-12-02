"""Lista "Watch later": sceny i filmy odlozone na pozniej, per urzadzenie (zgloszenie
cbbd8835, 24.11.2026). Osobno od ulubionych: ulubione trzyma sie na stale, a z tej listy
pozycja znika sama, gdy obejrzy sie ja do konca (app/api/watch.py)."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WatchLaterScene(Base):
    __tablename__ = "watch_later_scenes"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scene_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scenes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WatchLaterMovie(Base):
    __tablename__ = "watch_later_movies"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    movie_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("movies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
