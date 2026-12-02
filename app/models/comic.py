"""Komiksy (migracja 0068, 26.11.2026). Opis tabel w alembic/versions/20261126_0068_comics.py."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPKMixin


class Comic(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "comics"

    title: Mapped[str] = mapped_column(String(512), nullable=False)
    title_normalized: Mapped[str] = mapped_column(String(512), nullable=False)
    # Tytul bez dopiskow w nawiasach ("Lucia (GTA6) [Rocner]" -> "lucia"), klucz deduplikacji.
    title_core: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    slug: Mapped[str | None] = mapped_column(String(512))
    cover_url: Mapped[str | None] = mapped_column(String(2048))
    description: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str | None] = mapped_column(String(32))  # Western, Manga, 3D...
    status: Mapped[str | None] = mapped_column(String(32))  # OnGoing, Completed
    chapter_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    views: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    site_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ComicSource(UUIDPKMixin, Base):
    __tablename__ = "comic_sources"
    __table_args__ = (UniqueConstraint("url", name="uq_comic_sources_url"),)

    comic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    origin: Mapped[str] = mapped_column(String(64), nullable=False)  # allporncomic | novelcrow | multporn
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    cover_url: Mapped[str | None] = mapped_column(String(2048))
    chapter_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    views: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    site_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    dead_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dead_reason: Mapped[str | None] = mapped_column(String(512))


class ComicChapter(UUIDPKMixin, Base):
    __tablename__ = "comic_chapters"
    __table_args__ = (UniqueConstraint("url", name="uq_comic_chapters_url"),)

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comic_sources.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str | None] = mapped_column(String(512))
    position: Mapped[int] = mapped_column(Integer, nullable=False)  # 0 = pierwszy rozdzial
    released_at: Mapped[date | None] = mapped_column(Date)
    views: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    page_urls: Mapped[list | None] = mapped_column(JSONB)
    page_count: Mapped[int | None] = mapped_column(Integer)
    pages_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ComicTag(Base):
    __tablename__ = "comic_tags"

    comic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="genre", server_default="genre")


class ComicArtist(UUIDPKMixin, Base):
    __tablename__ = "comic_artists"

    name: Mapped[str] = mapped_column(String(256), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ComicArtistLink(Base):
    __tablename__ = "comic_artist_links"

    comic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True
    )
    artist_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comic_artists.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class ComicReadProgress(Base):
    __tablename__ = "comic_read_progress"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    comic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comic_chapters.id", ondelete="SET NULL")
    )
    page_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    finished: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    last_read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class FavoriteComic(Base):
    __tablename__ = "favorite_comics"

    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    comic_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
