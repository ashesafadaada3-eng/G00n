"""comics: komiksy z allporncomic i novelcrow (26.11.2026).

comics to kanoniczny komiks (deduplikacja po tytule i artystach miedzy stronami),
comic_sources to jego wpisy na stronach, comic_chapters rozdzialy wpisu (adresy obrazkow
pobierane przy pierwszym czytaniu i trzymane w page_urls). Tagi z istniejacej tabeli tags
(gatunki, parodie i postaci odroznia comic_tags.kind), artysci osobno. Postep czytania i
ulubione per urzadzenie, jak przy filmach.

Revision ID: 0068_comics
Revises: 0067_content_filter_scenes
Create Date: 2026-11-26
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0068_comics"
down_revision: str | None = "0067_content_filter_scenes"
branch_labels = None
depends_on = None

_uuid_pk = dict(primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "comics",
        sa.Column("id", UUID(as_uuid=True), **_uuid_pk),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("title_normalized", sa.String(512), nullable=False),
        sa.Column("title_core", sa.String(512), nullable=False),
        sa.Column("slug", sa.String(512)),
        sa.Column("cover_url", sa.String(2048)),
        sa.Column("description", sa.Text()),
        sa.Column("kind", sa.String(32)),
        sa.Column("status", sa.String(32)),
        sa.Column("chapter_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("views", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("site_updated_at", sa.DateTime(timezone=True)),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_comics_title_core", "comics", ["title_core"])
    op.create_index("ix_comics_site_updated_at", "comics", [sa.text("site_updated_at DESC NULLS LAST")])
    op.create_index("ix_comics_views", "comics", [sa.text("views DESC")])
    op.execute("CREATE INDEX ix_comics_title_trgm ON comics USING gin (title_normalized gin_trgm_ops)")

    op.create_table(
        "comic_sources",
        sa.Column("id", UUID(as_uuid=True), **_uuid_pk),
        sa.Column("comic_id", UUID(as_uuid=True), sa.ForeignKey("comics.id", ondelete="CASCADE"), nullable=False),
        sa.Column("origin", sa.String(64), nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("external_id", sa.String(64)),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("cover_url", sa.String(2048)),
        sa.Column("chapter_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("views", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("site_updated_at", sa.DateTime(timezone=True)),
        _ts("first_seen_at"),
        _ts("last_seen_at"),
        sa.Column("dead_at", sa.DateTime(timezone=True)),
        sa.Column("dead_reason", sa.String(512)),
        sa.UniqueConstraint("url", name="uq_comic_sources_url"),
    )
    op.create_index("ix_comic_sources_comic_id", "comic_sources", ["comic_id"])

    op.create_table(
        "comic_chapters",
        sa.Column("id", UUID(as_uuid=True), **_uuid_pk),
        sa.Column("source_id", UUID(as_uuid=True), sa.ForeignKey("comic_sources.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("title", sa.String(512)),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("released_at", sa.Date()),
        sa.Column("views", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("page_urls", JSONB()),
        sa.Column("page_count", sa.Integer()),
        sa.Column("pages_fetched_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("url", name="uq_comic_chapters_url"),
    )
    op.create_index("ix_comic_chapters_source_pos", "comic_chapters", ["source_id", "position"])

    op.create_table(
        "comic_tags",
        sa.Column("comic_id", UUID(as_uuid=True), sa.ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tag_id", UUID(as_uuid=True), sa.ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default="genre"),
    )
    op.create_index("ix_comic_tags_tag_id", "comic_tags", ["tag_id"])

    op.create_table(
        "comic_artists",
        sa.Column("id", UUID(as_uuid=True), **_uuid_pk),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("name_normalized", sa.String(256), nullable=False),
        sa.Column("slug", sa.String(256), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("name_normalized", name="uq_comic_artists_name_normalized"),
        sa.UniqueConstraint("slug", name="uq_comic_artists_slug"),
    )
    op.create_table(
        "comic_artist_links",
        sa.Column("comic_id", UUID(as_uuid=True), sa.ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("artist_id", UUID(as_uuid=True), sa.ForeignKey("comic_artists.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    op.create_index("ix_comic_artist_links_artist_id", "comic_artist_links", ["artist_id"])

    op.create_table(
        "comic_read_progress",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("comic_id", UUID(as_uuid=True), sa.ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("chapter_id", UUID(as_uuid=True), sa.ForeignKey("comic_chapters.id", ondelete="SET NULL")),
        sa.Column("page_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("finished", sa.Boolean(), nullable=False, server_default="false"),
        _ts("last_read_at"),
    )
    op.create_index("ix_comic_read_progress_device_last", "comic_read_progress",
                    ["device_id", sa.text("last_read_at DESC")])

    op.create_table(
        "favorite_comics",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("comic_id", UUID(as_uuid=True), sa.ForeignKey("comics.id", ondelete="CASCADE"), primary_key=True),
        _ts("created_at"),
    )


def downgrade() -> None:
    op.drop_table("favorite_comics")
    op.drop_table("comic_read_progress")
    op.drop_table("comic_artist_links")
    op.drop_table("comic_artists")
    op.drop_table("comic_tags")
    op.drop_table("comic_chapters")
    op.drop_table("comic_sources")
    op.drop_table("comics")
