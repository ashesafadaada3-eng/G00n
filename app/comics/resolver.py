"""Zapis komiksu ze strony do bazy i deduplikacja miedzy stronami (26.11.2026).

Ten sam komiks bywa na allporncomic i novelcrow pod tym samym tytulem z dopiskami w nawiasach
("Lucia (GTA6) [Rocner]"). Klucz to `title_core` (tytul bez nawiasow), a laczymy tylko gdy
zgadza sie tez artysta: krotkie tytuly ("Lucia", "Ginger") maja wielu autorow. Bez artystow
po obu stronach wymagamy calego tytulu i tej samej liczby rozdzialow. Wpis z tej samej strony
nigdy nie dolacza do komiksu, ktory juz ma wpis z tej strony (to bylby inny komiks).
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.comics.madara import original_image
from app.comics.parsed import ParsedComic
from app.connectors.base import RawTag
from app.models.comic import (
    Comic,
    ComicArtist,
    ComicArtistLink,
    ComicChapter,
    ComicSource,
    ComicTag,
)
from app.normalize.scenes import normalize_tag
from app.normalize.text import clean_text, normalize, slugify
from app.resolve.tag_resolver import resolve_tag

log = logging.getLogger(__name__)

_BRACKETS_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}")

# Komiksy z nieletnimi postaciami nie wchodza do bazy w ogole (26.11.2026): oba serwisy maja
# gatunki "Shotacon" i "Lolicon" (ok. 950 komiksow w pierwszym imporcie). Sprawdzamy gatunki i
# tagi po slugu oraz parodie seriali, ktorych bohaterowie sa dziecmi.
MINOR_TAG_SQL = r"(^|-)(loli|lolis|lolicon|oppai-loli|shota|shotas|shotacon|toddler|toddlercon|child|children|underage|minor|minors|cub|cubs|preteen)(-|$)"
_MINOR_TAG_RE = re.compile(MINOR_TAG_SQL)
# Calych slugow (nie czlonow): multporn zamiast loli/shota ma kategorie "Mini Girl" i
# "Mini Male", a tagi uzytkownikow "Young" itp., xyzcomics tagi "young girl", "teenage"
# (1.12.2026). Czlon "young" lapalby "young-love", "teen" zostaje (18-19 lat w tytulach).
MINOR_TAG_SLUGS = frozenset({
    "mini-girl", "mini-male", "young", "young-and-tight", "elementary-school",
    "young-girl", "young-girls", "young-boy", "young-boys", "young-teen", "teenage", "teenager",
})
# Parodie kreskowek, w ktorych bohaterami sa dzieci (decyzja Jana 1.12.2026): blokada calej
# parodii, takze komiksow o doroslych postaciach (mama z Loud House). Klucz bez "the", spacji i
# apostrofow, bo strony pisza "The Loud House" i "Loud House", "Dexter's" i "Dexters".
# Od 1.12.2026 (druga decyzja Jana) tez zachodnie kreskowki z nastolatkami w rolach glownych
# (Teen Titans, Kim Possible, Steven Universe, Adventure Time, Ben 10, Avatar). Anime i
# Scooby-Doo osobno, a W.I.T.C.H. nie da sie odroznic od tagu "Witch".
MINOR_PARODIES = frozenset({
    "codenamekidsnextdoor", "codenamegirlsnextdoor", "loudhouse", "casagrandes", "gravityfalls",
    "fairlyoddparents", "calvinandhobbes", "grimadventuresofbillyandmandy", "billyandmandy",
    "dexterslaboratory", "powerpuffgirls", "rugrats", "allgrownup", "heyarnold", "recess",
    "phineasandferb", "jimmyneutron", "jimmyneutronboygenius", "amazingworldofgumball",
    "liloandstitch", "southpark", "peanuts", "doug", "arthur", "hilda", "bigcitygreens",
    "milomurphyslaw", "bluey", "doratheexplorer", "ededdneddy", "chalkzone", "rocketpower",
    "wildthornberrys", "invaderzim", "ducktales",
    "teentitans", "teentitansgo", "kimpossible", "stevenuniverse", "stevenuniversefuture",
    "adventuretime", "adventuretimefionnaandcake", "ben10", "ben10alienforce", "ben10ultimatealien",
    "ben10omniverse", "avatarthelastairbender", "legendofkorra", "starvstheforcesofevil",
    "dannyphantom", "owlhouse", "amphibia", "mylifeasateenagerobot", "bighero6",
    "bighero6theseries", "miraculousladybug", "miraculoustalesofladybugandcatnoir",
    "totallyspies", "proudfamily", "craigofthecreek", "infinitytrain",
    # anime z dziecmi w rolach glownych (trzecia decyzja Jana 1.12.2026)
    "boruto", "borutonarutonextgenerations", "spyxfamily",
})
# Nazwa z tagow (xyzcomics nie ma pola parodii) liczy sie od 8 znakow: "Arthur" czy "Hilda"
# jako tag to czesciej imie postaci niz serial. Krotkie, ale jednoznaczne nazwy osobno.
_PARODY_TAG_MIN = 8
_PARODY_TAG_SHORT_OK = frozenset({"ben10", "boruto", "rugrats", "bluey"})
_PARODY_KEY_SQL = r"regexp_replace(regexp_replace(t.slug, '^the-', ''), '[^a-z0-9]', '', 'g')"


def parody_key(name: str) -> str:
    slug = slugify(name) or ""
    return re.sub(r"[^a-z0-9]", "", slug.removeprefix("the-"))


def _minor_slug(name: str) -> bool:
    slug = slugify(name) or ""
    return bool(_MINOR_TAG_RE.search(slug)) or slug in MINOR_TAG_SLUGS


def depicts_minors(pc: ParsedComic) -> bool:
    names = [*pc.genres, *pc.tags, *pc.check_only_tags]
    if any(_minor_slug(n) for n in names):
        return True
    if any(parody_key(n) in MINOR_PARODIES for n in pc.parodies):
        return True
    return any(
        k in MINOR_PARODIES and (len(k) >= _PARODY_TAG_MIN or k in _PARODY_TAG_SHORT_OK)
        for k in map(parody_key, names)
    )


def purge_minor_comics(session: Session) -> int:
    """Usuwa komiksy z gatunkiem lub tagiem o nieletnich (i parodie z listy) razem z wpisami."""
    from sqlalchemy import text

    return session.execute(text(f"""
        delete from comics c where exists (
          select 1 from comic_tags ct join tags t on t.id = ct.tag_id
          where ct.comic_id = c.id and (
            (ct.kind in ('genre', 'tag') and (t.slug ~ :re or t.slug = any(:slugs)))
            or (ct.kind = 'parody' and {_PARODY_KEY_SQL} = any(:parodies))
            or (ct.kind in ('genre', 'tag') and {_PARODY_KEY_SQL} = any(:parodies)
                and (length({_PARODY_KEY_SQL}) >= :tag_min or {_PARODY_KEY_SQL} = any(:short_ok)))
          ))"""), {"re": MINOR_TAG_SQL, "slugs": sorted(MINOR_TAG_SLUGS),
                   "parodies": sorted(MINOR_PARODIES), "tag_min": _PARODY_TAG_MIN,
                   "short_ok": sorted(_PARODY_TAG_SHORT_OK)}).rowcount or 0
_TRAILING_RE = re.compile(r"\b(?:porn ?comics?|comics?|sex comics?|hentai)\s*$")
_ARTIST_IN_TITLE_RE = re.compile(r"\[([^\]]{2,64})\]\s*$")


def title_core(title: str) -> str:
    core = normalize(_BRACKETS_RE.sub(" ", title or ""))
    core = _TRAILING_RE.sub("", core).strip()
    return core or normalize(title)


def artists_of(pc: ParsedComic) -> list[str]:
    """Artysci z pola strony, a gdy go brak, z koncowego [Artysta] w tytule."""
    names = [clean_text(a) for a in pc.artists if clean_text(a)]
    if not names:
        m = _ARTIST_IN_TITLE_RE.search(pc.title or "")
        if m:
            names = [clean_text(m.group(1))]
    return [n for n in names if n]


def _artist_keys(names: list[str]) -> set[str]:
    """Bez spacji: "Amano 44" = "Amano44", "Mark Kleanup" = "Markkleanup"."""
    return {normalize(n).replace(" ", "") for n in names if normalize(n)}


def _comic_artist_keys(session: Session, comic_id: uuid.UUID) -> set[str]:
    rows = session.execute(
        select(ComicArtist.name_normalized)
        .join(ComicArtistLink, ComicArtistLink.artist_id == ComicArtist.id)
        .where(ComicArtistLink.comic_id == comic_id)
    ).all()
    return {r[0].replace(" ", "") for r in rows}


def same_artist(mine: set[str], theirs: set[str]) -> bool:
    """Wspolny artysta, takze z dopiskiem: "johnpersons" = "johnpersonscom", "jmoz" nie (za krotki)."""
    if mine & theirs:
        return True
    return any(
        min(len(a), len(b)) >= 6 and (a.startswith(b) or b.startswith(a)) for a in mine for b in theirs
    )


def find_duplicate(session: Session, pc: ParsedComic) -> Comic | None:
    for title in dict.fromkeys(t for t in (pc.title, pc.alt_title) if t):
        found = _find_duplicate(session, pc, title)
        if found is not None:
            return found
    return None


def _find_duplicate(session: Session, pc: ParsedComic, title: str) -> Comic | None:
    core = title_core(title)
    if len(core) < 3:
        return None
    my_artists = _artist_keys(artists_of(pc))
    my_title = normalize(title)
    candidates = session.execute(
        select(Comic).where(Comic.title_core == core).order_by(Comic.created_at).limit(25)
    ).scalars().all()
    for cand in candidates:
        same_site = session.execute(
            select(ComicSource.id).where(ComicSource.comic_id == cand.id, ComicSource.origin == pc.origin)
        ).first()
        if same_site:
            continue
        their = _comic_artist_keys(session, cand.id)
        # Artysta z tytulu kandydata ("[Amano44]"), gdy pole strony mowi inaczej ("Amano").
        bracket = _ARTIST_IN_TITLE_RE.search(cand.title or "")
        if their and bracket:
            their |= _artist_keys([bracket.group(1)])
        if my_artists and their:
            if same_artist(my_artists, their):
                return cand
            continue
        if not my_artists and not their and cand.title_normalized == my_title and (
            cand.chapter_count == len(pc.chapters)
        ):
            return cand
    return None


def _get_artist(session: Session, name: str) -> ComicArtist | None:
    key = normalize(name)
    if not key:
        return None
    artist = session.execute(select(ComicArtist).where(ComicArtist.name_normalized == key)).scalar_one_or_none()
    if artist is not None:
        return artist
    base = slugify(name) or "artist"
    slug, n = base, 1
    while session.execute(select(ComicArtist.id).where(ComicArtist.slug == slug)).first():
        n += 1
        slug = f"{base}-{n}"
    artist = ComicArtist(name=name[:256], name_normalized=key[:256], slug=slug[:256])
    session.add(artist)
    session.flush()
    return artist


def _sync_tags(session: Session, comic_id: uuid.UUID, pc: ParsedComic) -> None:
    for kind, names in (("genre", pc.genres), ("tag", pc.tags), ("parody", pc.parodies),
                        ("character", pc.characters)):
        for name in names:
            tag = resolve_tag(session, norm=normalize_tag(RawTag(name=name)))
            if tag is None:
                continue
            session.execute(
                pg_insert(ComicTag.__table__)
                .values(comic_id=comic_id, tag_id=tag.id, kind=kind)
                .on_conflict_do_nothing(index_elements=["comic_id", "tag_id"])
            )


def _sync_artists(session: Session, comic_id: uuid.UUID, pc: ParsedComic) -> None:
    for name in artists_of(pc):
        artist = _get_artist(session, name)
        if artist is None:
            continue
        session.execute(
            pg_insert(ComicArtistLink.__table__)
            .values(comic_id=comic_id, artist_id=artist.id)
            .on_conflict_do_nothing(index_elements=["comic_id", "artist_id"])
        )


def _sync_chapters(session: Session, source: ComicSource, pc: ParsedComic, now: datetime) -> None:
    existing = {
        c.url: c for c in session.execute(
            select(ComicChapter).where(ComicChapter.source_id == source.id)
        ).scalars()
    }
    emptied: set[uuid.UUID] = set()
    for ch in pc.chapters:
        row = existing.get(ch.url)
        if row is None:
            # Ten sam adres rozdzialu w innym wpisie (strona przeniosla rozdzial albo multporn
            # polaczyl osobne komiksy w serie): przepinamy.
            row = session.execute(select(ComicChapter).where(ComicChapter.url == ch.url)).scalar_one_or_none()
            if row is None:
                row = ComicChapter(source_id=source.id, url=ch.url, position=ch.position)
                session.add(row)
            elif row.source_id != source.id:
                emptied.add(row.source_id)
            row.source_id = source.id
            existing[ch.url] = row
        row.title = (ch.title or None) and ch.title[:512]
        row.position = ch.position
        row.views = ch.views or row.views or 0
        if ch.released_at:
            row.released_at = ch.released_at
        if ch.page_urls and ch.page_urls != row.page_urls:
            row.page_urls = ch.page_urls
            row.page_count = len(ch.page_urls)
            row.pages_fetched_at = now
    session.flush()
    for old_id in emptied:
        if session.execute(select(ComicChapter.id).where(ComicChapter.source_id == old_id).limit(1)).first():
            continue
        old = session.get(ComicSource, old_id)
        old.dead_at, old.dead_reason, old.chapter_count = now, "chapters moved to another entry", 0
        session.flush()
        old_comic = session.get(Comic, old.comic_id)
        if old_comic is not None and old_comic.id != source.comic_id:
            refresh_aggregates(session, old_comic)


def refresh_aggregates(session: Session, comic: Comic) -> None:
    """Liczby komiksu z jego zywych wpisow: rozdzialy z najdluzszego, wyswietlenia razem."""
    row = session.execute(
        select(
            func.max(ComicSource.chapter_count),
            func.coalesce(func.sum(ComicSource.views), 0),
            func.max(ComicSource.site_updated_at),
        ).where(ComicSource.comic_id == comic.id, ComicSource.dead_at.is_(None))
    ).one()
    comic.chapter_count = row[0] or 0
    comic.views = int(row[1] or 0)
    comic.site_updated_at = row[2] or comic.site_updated_at


def upsert_comic(session: Session, pc: ParsedComic) -> tuple[Comic | None, str]:
    """Zwraca (komiks, wynik): 'new' nowy komiks, 'merged' nowy wpis dolaczony do istniejacego
    komiksu z innej strony, 'updated' znany wpis, 'blocked' (None) komiks z nieletnimi."""
    now = datetime.now(UTC)
    source = session.execute(select(ComicSource).where(ComicSource.url == pc.url)).scalar_one_or_none()
    if source is None and pc.chapters:
        # Seria z multporn: adres wpisu to pierwsza czesc i zmienia sie, gdy strona dolinkuje
        # wczesniejsza czesc. Znany adres rozdzialu wskazuje ten sam wpis.
        source = session.execute(
            select(ComicSource)
            .join(ComicChapter, ComicChapter.source_id == ComicSource.id)
            .where(ComicSource.origin == pc.origin, ComicChapter.url.in_([c.url for c in pc.chapters]))
            .order_by(ComicSource.first_seen_at)
            .limit(1)
        ).scalar_one_or_none()
        if source is not None:
            source.url = pc.url
    if depicts_minors(pc):
        # Ten sam komiks z innej strony tez znika: tam po prostu brak tagu.
        victim = source.comic_id if source is not None else getattr(find_duplicate(session, pc), "id", None)
        if victim is not None:
            session.execute(Comic.__table__.delete().where(Comic.id == victim))
        return None, "blocked"
    outcome = "updated"
    if source is not None:
        comic = session.get(Comic, source.comic_id)
    else:
        comic = find_duplicate(session, pc)
        outcome = "merged" if comic is not None else "new"
        if comic is None:
            comic = Comic(
                title=pc.title[:512],
                title_normalized=normalize(pc.title)[:512],
                title_core=title_core(pc.title)[:512],
                slug=(slugify(pc.title) or None),
            )
            session.add(comic)
            session.flush()
        source = ComicSource(comic_id=comic.id, origin=pc.origin, url=pc.url, title=pc.title[:512])
        session.add(source)
        session.flush()

    source.title = pc.title[:512]
    source.external_id = pc.external_id
    source.cover_url = pc.cover_url
    source.chapter_count = len(pc.chapters)
    source.views = pc.views
    source.site_updated_at = pc.site_updated_at or source.site_updated_at
    source.last_seen_at = now
    source.dead_at = None
    source.dead_reason = None

    if not comic.cover_url and pc.cover_url:
        comic.cover_url = pc.cover_url
    if not comic.description and pc.description:
        comic.description = pc.description
    comic.kind = comic.kind or pc.kind
    if pc.status:
        comic.status = pc.status
    comic.updated_at = now

    _sync_chapters(session, source, pc, now)
    _sync_artists(session, comic.id, pc)
    _sync_tags(session, comic.id, pc)
    session.flush()
    refresh_aggregates(session, comic)
    return comic, outcome


def cover_full(url: str | None) -> str | None:
    return original_image(url)
