import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPKMixin


class EntityKind(str, enum.Enum):
    scene = "scene"
    performer = "performer"
    studio = "studio"
    tag = "tag"
    movie = "movie"


class ExternalRecord(UUIDPKMixin, Base):
    """Ślad encji z konkretnego źródła: raw_hash payloadu chroni przed reprocessingiem.

    Samego payloadu nie trzymamy od 2026-10-25 (migracja 0058): kod czytał tylko hash,
    a kolumna `raw` zajmowała 8,3 GB.
    """

    __tablename__ = "external_records"
    __table_args__ = (
        UniqueConstraint("source_id", "entity_kind", "external_id"),
    )

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_kind: Mapped[EntityKind] = mapped_column(
        Enum(EntityKind, name="entity_kind"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(String, nullable=False)
    raw_hash: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
