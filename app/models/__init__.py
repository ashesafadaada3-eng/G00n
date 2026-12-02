# Importy z `# noqa: F401` (bez wpisu w __all__) sa potrzebne tylko po to, zeby
# tabela trafila do Base.metadata (alembic/env.py bierze stad target_metadata).
from app.models.base import Base
from app.models.blacklist import BlacklistedPerformer, BlacklistedStudio, BlacklistedTag
from app.models.bug_report import BugReport
from app.models.clip import Clip, ClipTag
from app.models.clip_feed import ClipAffinity, ClipBlacklist, ClipFavorite, ClipFeedEvent, ClipSeen
from app.models.comic import (  # noqa: F401
    Comic,
    ComicArtist,
    ComicArtistLink,
    ComicChapter,
    ComicReadProgress,
    ComicSource,
    ComicTag,
    FavoriteComic,
)
from app.models.external_record import ExternalRecord
from app.models.favorite_movie import FavoriteMovie
from app.models.favorite_performer import FavoritePerformer
from app.models.favorite_scene import FavoriteScene
from app.models.favorite_site import FavoriteSite
from app.models.hidden_site import HiddenSite
from app.models.content_filter import ContentFilter
from app.models.favorite_studio import FavoriteStudio
from app.models.ingest_run import IngestRun
from app.models.merge_candidate import MergeCandidate
from app.models.movie import (
    Movie,
    MovieChapter,
    MovieExternalRef,
    MoviePerformer,
    MovieTag,
)
from app.models.movie_playback_source import MoviePlaybackSource
from app.models.performer import Performer, PerformerAlias, PerformerExternalRef
from app.models.play_progress import MoviePlayProgress, ScenePlayProgress
from app.models.playback_event import PlaybackEvent  # noqa: F401
from app.models.playback_source import PlaybackSource
from app.models.duration_backfill_queue import DurationBackfillQueue  # noqa: F401
from app.models.phash_backfill_queue import PhashBackfillQueue  # noqa: F401
from app.models.phash_blacklist import PhashBlacklist
from app.models.saved_search import SavedSearch
from app.models.source_stats import SourceStats  # noqa: F401
from app.models.survey_response import SurveyResponse
from app.models.supporter import (
    Supporter,
    SupporterCode,
    SupporterDevice,
    SupporterPayment,
    SupporterRedemption,
)
from app.models.scene import (
    Scene,
    SceneExternalRef,
    SceneFingerprint,
    ScenePerformer,
    SceneTag,
)
from app.models.source import Source
from app.models.studio import Studio, StudioAlias, StudioExternalRef
from app.models.tag import Tag
from app.models.tag_vertical_count import TagVerticalCount
from app.models.watch_later import WatchLaterMovie, WatchLaterScene

__all__ = [
    "Base",
    "BlacklistedPerformer",
    "BlacklistedStudio",
    "BlacklistedTag",
    "BugReport",
    "Clip",
    "ClipAffinity",
    "ClipBlacklist",
    "ClipFavorite",
    "ClipFeedEvent",
    "ClipSeen",
    "ClipTag",
    "ExternalRecord",
    "FavoriteMovie",
    "FavoritePerformer",
    "FavoriteScene",
    "FavoriteSite",
    "HiddenSite",
    "ContentFilter",
    "FavoriteStudio",
    "IngestRun",
    "MergeCandidate",
    "Movie",
    "MovieChapter",
    "MovieExternalRef",
    "MoviePerformer",
    "MoviePlaybackSource",
    "MovieTag",
    "Performer",
    "PerformerAlias",
    "PerformerExternalRef",
    "MoviePlayProgress",
    "ScenePlayProgress",
    "PlaybackSource",
    "PhashBlacklist",
    "SavedSearch",
    "Scene",
    "SceneExternalRef",
    "SceneFingerprint",
    "ScenePerformer",
    "SceneTag",
    "Source",
    "Studio",
    "StudioAlias",
    "SurveyResponse",
    "Supporter",
    "SupporterCode",
    "SupporterDevice",
    "SupporterPayment",
    "SupporterRedemption",
    "StudioExternalRef",
    "Tag",
    "TagVerticalCount",
    "WatchLaterMovie",
    "WatchLaterScene",
]
