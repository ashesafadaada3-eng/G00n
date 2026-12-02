// Cienki klient REST do backendu goon. Używa fetch + headerów X-API-Key.
import { getAppSignatureHash } from './native/antiTamper';
import { getDeviceId } from './storage';
import type {
  BlacklistKind,
  BlacklistOut,
  FavoriteAddOut,
  FavoriteListOut,
  WatchedPerformerListOut,
  FavoriteMovieAddOut,
  FavoriteMovieListOut,
  FavoriteSiteAddOut,
  FavoriteSiteListOut,
  FavoriteStudioAddOut,
  FavoriteStudioListOut,
  MovieListOut,
  MovieOut,
  WatchLaterOut,
  MoviesListParams,
  PerformerListOut,
  ComicCard,
  ComicDetail,
  ComicListOut,
  ComicPages,
  ComicProgress,
  ComicSort,
  ComicTagCount,
  CupBucket,
  ProgressOut,
  ResolveOut,
  SavedSearchOut,
  ScenesListParams,
  SceneListOut,
  SceneOut,
  SourceListOut,
  StudioListOut,
  TagListOut,
  WatchListOut,
  ClipAffinityOut,
  ClipEventIn,
  ClipFeedPage,
  ClipListOut,
  ClipOnboardingOptions,
  SupporterStatus,
} from './types';

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = 'ApiError';
  }
}

/** Adres strony z odpowiedzi 428 resolve (`{"detail": {"need_page_html": url}}`). */
function needPageHtmlUrl(message: string): string | null {
  try {
    const body = JSON.parse(message.replace(/^\d+:\s*/, ''));
    const url = body?.detail?.need_page_html;
    return typeof url === 'string' && /^https?:\/\//.test(url) ? url : null;
  } catch {
    return null;
  }
}

// Serwer ma na ekstrakcje 40 s (app/api/playback.py, _EXTRACT_BUDGET_SEC), do tego siec.
const RESOLVE_TIMEOUT_MS = 60_000;
// Hostery, ktore ta paczka rozwiazuje sama. Backend oddaje wtedy embed zamiast adresu z IP serwera
// (ten gra tylko przez proxy); starsze paczki dalej dostaja proxy, bo mixdrop w WebView nie gra.
const PHONE_HOSTERS_HEADER = { 'X-Goon-Hosters': 'mixdrop' };

export class GoonClient {
  constructor(readonly baseUrl: string, private apiKey: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, '');
  }

  // Auth headers shared between request() i raw fetch wrappers (DELETE/204
  // responses). Każdy hit do backendu MUSI zawierać X-App-Signature inaczej
  // backend zwraca 403 (anti-tamper sig check, patrz auth.py).
  private async _authHeaders(): Promise<Record<string, string>> {
    const sig = await getAppSignatureHash();
    const deviceId = await getDeviceId();
    return {
      'X-API-Key': this.apiKey,
      'X-Device-Id': deviceId,
      ...(sig ? { 'X-App-Signature': sig } : {}),
    };
  }

  // Backup/transfer: skopiuj stan (ulubione/blacklisty/progres/zapisane) z innego
  // urządzenia (jego device_id = kod transferu) na to. Nie rusza starego telefonu.
  async importFromDevice(
    sourceCode: string,
  ): Promise<{ device_id: string; imported: Record<string, number> }> {
    return this.request(`/me/import/${encodeURIComponent(sourceCode)}`, { method: 'POST' });
  }

  // OkHttp w RN nie ma zadnych timeoutow (0 = bez limitu), wiec zerwane polaczenie po
  // zmianie Wi-Fi na LTE trzymalo "Resolving..." w nieskonczonosc (przeglad kodu 2.11.2026).
  // Timer obejmuje tez czytanie odpowiedzi, nie tylko naglowki. Resolve dostaje wiecej,
  // bo serwer ma na ekstrakcje 40 s.
  private async request<T>(path: string, init?: RequestInit, timeoutMs = 30_000): Promise<T> {
    const auth = await this._authHeaders();
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      let res: Response;
      try {
        res = await fetch(`${this.baseUrl}${path}`, {
          ...init,
          signal: ctrl.signal,
          headers: {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            ...auth,
            ...(init?.headers || {}),
          },
        });
      } catch (e) {
        if (ctrl.signal.aborted) throw new ApiError(503, '503: request timed out');
        throw e;
      }
      if (!res.ok) {
        const text = await res.text().catch(() => res.statusText);
        throw new ApiError(res.status, `${res.status}: ${text}`);
      }
      // 204 No Content (np. mark-dead endpoints), puste body, `res.json()` rzuciłby
      // "JSON Parse error". To powodowało fałszywy "Failed" alert przy "Mark as invalid"
      // mimo że backend POPRAWNIE oznaczał link dead (bug-report 2026-05-28 Voe + 06-03).
      if (res.status === 204) {
        return undefined as T;
      }
      const data = (await res.json()) as T;
      // Backend zwraca path-only `/proxy/...` dla CDN-ów wymagających Referera
      // (thumbnails, stream URLs). Klient prefixuje baseUrl-em rekursywnie tak żeby
      // konsumenci dostali gotowe absolute URL-e bez per-screen logiki.
      return this._absolutizeProxyUrls(data);
    } finally {
      clearTimeout(timer);
    }
  }

  private _absolutizeProxyUrls<T>(data: T): T {
    if (data === null || data === undefined) return data;
    if (typeof data === 'string') {
      return (data.startsWith('/proxy/') ? `${this.baseUrl}${data}` : data) as unknown as T;
    }
    if (Array.isArray(data)) {
      return data.map((x) => this._absolutizeProxyUrls(x)) as unknown as T;
    }
    if (typeof data === 'object') {
      const out: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(data)) {
        out[k] = this._absolutizeProxyUrls(v);
      }
      return out as T;
    }
    return data;
  }

  async healthz(): Promise<{ status: string }> {
    return this.request('/healthz');
  }

  async listScenes(params: ScenesListParams = {}): Promise<SceneListOut> {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    if (params.studio_slugs && params.studio_slugs.length) {
      qs.set('studio_slugs', params.studio_slugs.join(','));
    }
    if (params.tags && params.tags.length) qs.set('tags', params.tags.join(','));
    if (params.performer_ids && params.performer_ids.length) {
      qs.set('performer_ids', params.performer_ids.join(','));
    }
    if (params.has_playback !== undefined) qs.set('has_playback', String(params.has_playback));
    // Default: filtrujemy sceny <60s, bug-report 2026-05-23 (40cd28aa):
    // "Takie sceny po 1 min to można wywalić". Pornapp/freshporno czasem
    // zassuje teasery/trailery 30-50s, które są bezużyteczne na listach.
    // Caller może override przez explicit 0 (lub null), np. admin browse.
    //
    // UWAGA, drugie dno: w SQL `duration_sec >= 60` jest NIEPRAWDĄ dla NULL, więc ten
    // próg wycina też sceny o NIEZNANEJ długości, a nie tylko krótkie. Dla głównego
    // feedu to akceptowalne, ale przy wejściu w KONKRETNY serwis/performera/tag ukrywał
    // ogromne części katalogu i wyglądał jak zatrzymany ingest (zgłoszenia 2026-08-20:
    // hentaimama 0 scen, porndish "zaprzestał ingestu"). Pomiar: 100% scen supjav,
    // hentaigasm, hentaimama, hentaiplay, javflix i xanimeporn ma duration NULL, do tego
    // xhamster 90%, porndish 89%, porntrex 77%. Ekrany drill-down przekazują więc 0.
    const minDur = params.min_duration_sec ?? 60;
    if (minDur > 0) qs.set('min_duration_sec', String(minDur));
    if (params.max_duration_sec !== undefined)
      qs.set('max_duration_sec', String(params.max_duration_sec));
    if (params.hide_short_sec) qs.set('hide_short_sec', String(params.hide_short_sec));
    if (params.released_within_days !== undefined)
      qs.set('released_within_days', String(params.released_within_days));
    if (params.min_quality_p !== undefined) qs.set('min_quality_p', String(params.min_quality_p));
    if (params.include_stubs !== undefined) qs.set('include_stubs', String(params.include_stubs));
    // Wertykał (animation/jav): backend odcina go od głównego feedu i odwrotnie.
    if (params.vertical) qs.set('vertical', params.vertical);
    if (params.origin) qs.set('origin', params.origin);
    if (params.sort) qs.set('sort', params.sort);
    if (params.seed) qs.set('seed', params.seed);
    qs.set('page', String(params.page ?? 1));
    qs.set('per_page', String(params.per_page ?? 50));
    return this.request(`/scenes?${qs.toString()}`);
  }

  async listMovies(params: MoviesListParams = {}): Promise<MovieListOut> {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    if (params.studio_slugs && params.studio_slugs.length) {
      qs.set('studio_slugs', params.studio_slugs.join(','));
    }
    if (params.tags && params.tags.length) qs.set('tags', params.tags.join(','));
    if (params.performer_ids && params.performer_ids.length) {
      qs.set('performer_ids', params.performer_ids.join(','));
    }
    if (params.year_from !== undefined) qs.set('year_from', String(params.year_from));
    if (params.year_to !== undefined) qs.set('year_to', String(params.year_to));
    if (params.has_playback !== undefined) qs.set('has_playback', String(params.has_playback));
    if (params.sort) qs.set('sort', params.sort);
    if (params.hide_short_sec) qs.set('hide_short_sec', String(params.hide_short_sec));
    qs.set('page', String(params.page ?? 1));
    qs.set('per_page', String(params.per_page ?? 50));
    return this.request(`/movies?${qs.toString()}`);
  }

  async getMovie(movieId: string): Promise<MovieOut> {
    return this.request(`/movies/${movieId}`);
  }

  async resolveMoviePlayback(movieId: string, playbackId: string): Promise<ResolveOut> {
    // Filmy z tubow (od 23.11.2026) moga potrzebowac strony z telefonu jak sceny (perverzija).
    return this.resolveWithPageHtml(`/movies/${movieId}/playback/${playbackId}/resolve`);
  }

  // ---------------------------------------------------------------- komiksy (26.11.2026)

  async listComics(params: {
    q?: string;
    sort?: ComicSort;
    tag?: string;
    artist?: string;
    page?: number;
    per_page?: number;
  } = {}): Promise<ComicListOut> {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    qs.set('sort', params.sort ?? 'latest');
    if (params.tag) qs.set('tag', params.tag);
    if (params.artist) qs.set('artist', params.artist);
    qs.set('page', String(params.page ?? 1));
    qs.set('per_page', String(params.per_page ?? 36));
    return this.request(`/comics?${qs.toString()}`);
  }

  async getComic(id: string): Promise<ComicDetail> {
    return this.request(`/comics/${id}`);
  }

  async getComicPages(chapterId: string): Promise<ComicPages> {
    return this.request(`/comics/chapters/${chapterId}/pages`, undefined, 45_000);
  }

  async saveComicProgress(
    comicId: string,
    body: { chapter_id: string; page_index: number; finished?: boolean },
  ): Promise<ComicProgress> {
    return this.request(`/comics/${comicId}/progress`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ finished: false, ...body }),
    });
  }

  async continueComics(limit = 20): Promise<ComicCard[]> {
    return this.request(`/comics/continue?limit=${limit}`);
  }

  async comicTags(kind: 'genre' | 'parody' | 'character' | 'tag' = 'genre', limit = 200): Promise<ComicTagCount[]> {
    return this.request(`/comics/tags?kind=${kind}&limit=${limit}`);
  }

  async listFavoriteComics(): Promise<ComicCard[]> {
    return this.request('/favorites/comics');
  }

  async addFavoriteComic(comicId: string): Promise<void> {
    await this.request(`/favorites/comics/${comicId}`, { method: 'POST' });
  }

  async removeFavoriteComic(comicId: string): Promise<void> {
    await this.request(`/favorites/comics/${comicId}`, { method: 'DELETE' });
  }

  async addSceneFavorite(sceneId: string): Promise<void> {
    await this.request(`/scene-favorites/${sceneId}`, { method: 'POST' });
  }

  async listSceneFavorites(): Promise<{ items: SceneOut[]; total: number }> {
    return this.request('/scene-favorites');
  }

  async removeSceneFavorite(sceneId: string): Promise<void> {
    await this.request(`/scene-favorites/${sceneId}`, { method: 'DELETE' });
  }

  // Watch later (zgloszenie cbbd8835): sceny i filmy na pozniej, obejrzane do konca
  // schodza z listy same (backend, zapis postepu).
  async listWatchLater(): Promise<WatchLaterOut> {
    return this.request('/watch-later');
  }

  async setWatchLater(kind: 'scene' | 'movie', id: string, saved: boolean): Promise<void> {
    await this.request(`/watch-later/${kind}s/${id}`, { method: saved ? 'POST' : 'DELETE' });
  }

  // Saved searches, zapisane słowa kluczowe (user-report mobilism).
  async listSavedSearches(): Promise<SavedSearchOut[]> {
    return this.request('/saved-searches');
  }

  async addSavedSearch(query: string): Promise<SavedSearchOut> {
    return this.request('/saved-searches', {
      method: 'POST',
      body: JSON.stringify({ query }),
    });
  }

  async removeSavedSearch(id: string): Promise<void> {
    await this.request(`/saved-searches/${id}`, { method: 'DELETE' });
  }

  async listTags(params: {
    q?: string;
    order?: 'popular' | 'name';
    page?: number;
    per_page?: number;
    for_movies?: boolean;
    only_with_content?: boolean;
    // Wertykał: lista tagów TEJ sekcji. Bez tego zakładka animacji dostawała
    // zachodnie słownictwo, a główny feed 2664 tagi, których nie ma czym wypełnić.
    vertical?: string;
    /** Tylko tagi z co najmniej tyloma scenami (lista A-Z). */
    min_scenes?: number;
  } = {}): Promise<TagListOut> {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    qs.set('order', params.order ?? 'popular');
    qs.set('page', String(params.page ?? 1));
    qs.set('per_page', String(params.per_page ?? 200));
    if (params.for_movies) qs.set('for_movies', 'true');
    if (params.only_with_content) qs.set('only_with_content', 'true');
    if (params.vertical) qs.set('vertical', params.vertical);
    if (params.min_scenes) qs.set('min_scenes', String(params.min_scenes));
    return this.request(`/tags?${qs.toString()}`);
  }

  async listPerformers(params: {
    q?: string;
    order?: 'scene_count' | 'name';
    page?: number;
    per_page?: number;
    vertical?: string;
    cup?: CupBucket[];
    breasts?: 'natural' | 'fake';
  } = {}): Promise<PerformerListOut> {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    qs.set('order', params.order ?? 'scene_count');
    qs.set('page', String(params.page ?? 1));
    qs.set('per_page', String(params.per_page ?? 100));
    // Bez tego zakladka JAV pokazywala zachodnia obsade: `performers.scene_count` liczy
    // wylacznie glowny feed, wiec 1392 nazwiska JAV mialy tam 0 i szly na koniec listy.
    if (params.vertical) qs.set('vertical', params.vertical);
    if (params.cup?.length) qs.set('cup', params.cup.join(','));
    if (params.breasts) qs.set('breasts', params.breasts);
    return this.request(`/performers?${qs.toString()}`);
  }

  async refreshPerformer(performerId: string, pages = 2): Promise<{
    performer_id: string;
    canonical_name: string;
    counters: Record<string, Record<string, number>>;
    new_scenes: number;
    last_searched_at: string | null;
    /** "started" = backend mieli w tle i sceny dopiszą się za chwilę (od 2026-08-26). */
    status?: string;
  }> {
    return this.request(`/performers/${performerId}/refresh?pages=${pages}`, {
      method: 'POST',
    });
  }

  async markPlaybackDead(sceneId: string, playbackId: string): Promise<void> {
    await this.request(`/scenes/${sceneId}/playback/${playbackId}/mark-dead`, {
      method: 'POST',
    });
  }

  // Long-press tile akcje. hideScene → wszystkie playback dead (scena znika z list).
  async hideScene(sceneId: string): Promise<{ scene_id: string; playback_marked_dead: number }> {
    return this.request(`/scenes/${sceneId}/hide`, { method: 'POST' });
  }

  // Scal `dropId` w `keepId` (mark-duplicate flow: long-press dup → wybór oryginału).
  async mergeDuplicateScene(keepId: string, dropId: string): Promise<{ keep_id: string; dropped_id: string }> {
    return this.request(`/scenes/${keepId}/merge/${dropId}`, { method: 'POST' });
  }

  async mergeDuplicateMovie(keepId: string, dropId: string): Promise<{ keep_id: string; dropped_id: string }> {
    return this.request(`/movies/${keepId}/merge/${dropId}`, { method: 'POST' });
  }

  async markMoviePlaybackDead(movieId: string, playbackId: string): Promise<void> {
    await this.request(`/movies/${movieId}/playback/${playbackId}/mark-dead`, {
      method: 'POST',
    });
  }

  async listSources(): Promise<SourceListOut> {
    return this.request('/sources');
  }

  /** Telemetria odtwarzania (fire-and-forget), zasila health/szybkość w rankingu
   * źródeł. Best-effort: błąd jest połykany, nie może psuć playbacku. */
  async reportPlaybackEvent(ev: {
    origin: string;
    /** 'abandoned': wyjscie przed pierwsza klatka, error_kind mowi, na jakim etapie.
     *  Serwer nie liczy tego jako porazki w rankingu (22.11.2026). */
    status: 'success' | 'error' | 'abandoned';
    scene_id?: string;
    error_kind?: string;
    error_detail?: string;
    ttff_ms?: number;
    via?: string;
    /** Od tapniecia w zrodlo do pierwszej klatki (lib/playAttempt.ts). */
    total_ms?: number;
    /** Host embedu, przez ktory poszlo odtwarzanie. */
    hoster?: string;
  }): Promise<void> {
    try {
      await this.request('/playback-events', {
        method: 'POST',
        body: JSON.stringify(ev),
      });
    } catch {
      // świadomie ignorujemy, telemetria nie jest krytyczna
    }
  }

  async listStudios(params: {
    q?: string;
    order?: 'name' | 'scene_count';
    page?: number;
    per_page?: number;
    for_movies?: boolean;
    only_with_content?: boolean;
  } = {}): Promise<StudioListOut> {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    qs.set('order', params.order ?? 'name');
    qs.set('page', String(params.page ?? 1));
    qs.set('per_page', String(params.per_page ?? 200));
    if (params.for_movies) qs.set('for_movies', 'true');
    if (params.only_with_content) qs.set('only_with_content', 'true');
    return this.request(`/studios?${qs.toString()}`);
  }

  async getScene(id: string): Promise<SceneOut> {
    return this.request(`/scenes/${id}`);
  }

  async getSimilarScenes(id: string, limit = 12): Promise<SceneListOut> {
    return this.request(`/scenes/${id}/similar?limit=${limit}`);
  }

  async resolvePlayback(sceneId: string, playbackId: string): Promise<ResolveOut> {
    return this.resolveWithPageHtml(`/scenes/${sceneId}/playback/${playbackId}/resolve`);
  }

  private async resolveWithPageHtml(path: string): Promise<ResolveOut> {
    // X-Goon-Page-Html: umiemy pobrać stronę sami, gdy Cloudflare nie wpuszcza serwera.
    // Backend odpowiada wtedy 428 z adresem, a my odsyłamy jej HTML (lib/pageHtml.tsx).
    const headers = { 'X-Goon-Page-Html': '1', ...PHONE_HOSTERS_HEADER };
    try {
      return await this.request<ResolveOut>(path, { method: 'POST', headers }, RESOLVE_TIMEOUT_MS);
    } catch (e) {
      const pageUrl = e instanceof ApiError && e.status === 428 ? needPageHtmlUrl(e.message) : null;
      if (!pageUrl) throw e;
      const { fetchPageHtml } = await import('./lib/pageHtml');
      let html: string;
      try {
        html = await fetchPageHtml(pageUrl);
      } catch {
        // Jak chwilowy błąd serwera: ekran sceny proponuje ponowienie, nie otwiera strony.
        throw new ApiError(503, '503: page fetch on the phone failed');
      }
      return this.request<ResolveOut>(
        path,
        { method: 'POST', headers, body: JSON.stringify({ page_html: html }) },
        RESOLVE_TIMEOUT_MS,
      );
    }
    // Note: `/proxy/...` URLs są absolutyzowane w `request()` rekursywnie.
  }

  /** `counts: false` = bez liczników +N (tylko stan gwiazdki, serwer odpowiada od razu). */
  async listFavorites(opts: { counts?: boolean } = {}): Promise<FavoriteListOut> {
    return this.request(opts.counts === false ? '/favorites?counts=false' : '/favorites');
  }

  /**
   * Ile obejrzanych scen ma kazda aktorka (to urzadzenie), od najczesciej ogladanych.
   * Serwer domyslnie oddaje pierwsza setke; `limit` do 5000, `performerId` = tylko ta jedna.
   */
  async listWatchedPerformers(
    minCount = 2,
    opts: { limit?: number; performerId?: string } = {},
  ): Promise<WatchedPerformerListOut> {
    const qs = new URLSearchParams({ min_count: String(minCount) });
    if (opts.limit) qs.set('limit', String(opts.limit));
    if (opts.performerId) qs.set('performer_id', opts.performerId);
    return this.request(`/favorites/watched?${qs.toString()}`);
  }

  async addFavorite(performerId: string): Promise<FavoriteAddOut> {
    return this.request(`/favorites/${performerId}`, { method: 'POST' });
  }

  async removeFavorite(performerId: string): Promise<void> {
    await this.request(`/favorites/${performerId}`, { method: 'DELETE' });
  }

  async markFavoriteSeen(performerId: string): Promise<void> {
    await this.request(`/favorites/${performerId}/seen`, { method: 'POST' });
  }

  async listFavoriteStudios(opts: { counts?: boolean } = {}): Promise<FavoriteStudioListOut> {
    return this.request(opts.counts === false ? '/favorites/studios?counts=false' : '/favorites/studios');
  }

  async addFavoriteStudio(studioId: string): Promise<FavoriteStudioAddOut> {
    return this.request(`/favorites/studios/${studioId}`, { method: 'POST' });
  }

  async removeFavoriteStudio(studioId: string): Promise<void> {
    await this.request(`/favorites/studios/${studioId}`, { method: 'DELETE' });
  }

  async markFavoriteStudioSeen(studioId: string): Promise<void> {
    await this.request(`/favorites/studios/${studioId}/seen`, { method: 'POST' });
  }

  // Przypiete strony (zakladka Sites). Origin ma dwukropek (`tube:hqpornercom`), wiec
  // idzie przez encodeURIComponent.
  async listFavoriteSites(): Promise<FavoriteSiteListOut> {
    return this.request('/favorites/sites');
  }

  async addFavoriteSite(origin: string): Promise<FavoriteSiteAddOut> {
    return this.request(`/favorites/sites/${encodeURIComponent(origin)}`, { method: 'POST' });
  }

  async removeFavoriteSite(origin: string): Promise<void> {
    await this.request(`/favorites/sites/${encodeURIComponent(origin)}`, { method: 'DELETE' });
  }

  // Ukryte strony (lista w GET /blacklist, pole `sites`).
  async hideSite(origin: string): Promise<void> {
    await this.request(`/blacklist/sites/${encodeURIComponent(origin)}`, { method: 'POST' });
  }

  async unhideSite(origin: string): Promise<void> {
    await this.request(`/blacklist/sites/${encodeURIComponent(origin)}`, { method: 'DELETE' });
  }

  /** Gotowy filtr tresci (np. 'lgbt'): wlacza albo wylacza dla tego urzadzenia. */
  async setContentFilter(name: string, on: boolean): Promise<void> {
    await this.request(`/blacklist/filters/${encodeURIComponent(name)}`, { method: on ? 'POST' : 'DELETE' });
  }

  async listFavoriteMovies(): Promise<FavoriteMovieListOut> {
    return this.request('/favorites/movies');
  }

  async addFavoriteMovie(movieId: string): Promise<FavoriteMovieAddOut> {
    return this.request(`/favorites/movies/${movieId}`, { method: 'POST' });
  }

  async removeFavoriteMovie(movieId: string): Promise<void> {
    await this.request(`/favorites/movies/${movieId}`, { method: 'DELETE' });
  }

  async markFavoriteMovieSeen(movieId: string): Promise<void> {
    await this.request(`/favorites/movies/${movieId}/seen`, { method: 'POST' });
  }

  async removeTagFromScene(sceneId: string, tagId: string): Promise<void> {
    await this.request(`/scenes/${sceneId}/tags/${tagId}`, { method: 'DELETE' });
  }

  async removePerformerFromScene(sceneId: string, performerId: string): Promise<void> {
    await this.request(`/scenes/${sceneId}/performers/${performerId}`, { method: 'DELETE' });
  }

  async enrichSceneTags(sceneId: string): Promise<{
    scene_id: string;
    added: number;
    tube_used: string | null;
    tags: string[];
  }> {
    return this.request(`/scenes/${sceneId}/enrich-tags`, { method: 'POST' });
  }

  async enrichSceneDuration(sceneId: string): Promise<{
    scene_id: string;
    duration_sec: number | null;
    tube_used: string | null;
  }> {
    return this.request(`/scenes/${sceneId}/enrich-duration`, { method: 'POST' });
  }

  async enrichSceneThumbnail(sceneId: string, force = false): Promise<{
    scene_id: string;
    thumbnail_url: string | null;
    tube_used: string | null;
    sources_updated: number;
  }> {
    const qs = force ? '?force=true' : '';
    return this.request(`/scenes/${sceneId}/enrich-thumbnail${qs}`, { method: 'POST' });
  }

  async submitBugReport(payload: {
    message: string;
    screen_name?: string | null;
    app_version?: string | null;
    scene_id?: string | null;
    screenshot_b64?: string | null;
  }): Promise<{ id: string }> {
    return this.request('/bug-reports', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  // Wspierajacy: status urzadzenia, kody, przypiecie do wsparcia innego urzadzenia, platnosc
  // (adres strony operatora do otwarcia w przegladarce).
  async getSupporter(): Promise<SupporterStatus> {
    return this.request('/supporter');
  }

  async redeemSupporterCode(code: string): Promise<SupporterStatus> {
    return this.request('/supporter/redeem', { method: 'POST', body: JSON.stringify({ code }) });
  }

  async linkSupporter(sourceDevice: string): Promise<SupporterStatus> {
    return this.request('/supporter/link', {
      method: 'POST',
      body: JSON.stringify({ source_device: sourceDevice }),
    });
  }

  async supporterCheckout(plan: string): Promise<{ payment_id: string; url: string }> {
    return this.request('/supporter/checkout', { method: 'POST', body: JSON.stringify({ plan }) });
  }

  async supporterPayment(paymentId: string): Promise<{ status: string; granted: boolean }> {
    return this.request(`/supporter/payments/${encodeURIComponent(paymentId)}`);
  }

  // Jednorazowa ankieta in-app (SurveyModal). Backend decyduje, czy pytac to urzadzenie
  // (bramka po obejrzanych scenach) i czy juz odpowiedzialo.
  async getCurrentSurvey(): Promise<{ id: string; eligible: boolean; answered: boolean }> {
    return this.request('/survey/current');
  }

  async submitSurvey(
    surveyId: string,
    payload: {
      answers: Record<string, string | string[]>;
      free_text?: string | null;
      app_version?: string | null;
    },
  ): Promise<{ status: string }> {
    return this.request(`/survey/${encodeURIComponent(surveyId)}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async listMyBugReports(): Promise<{
    items: {
      id: string;
      created_at: string;
      screen_name: string | null;
      message: string;
      response: string | null;
      responded_at: string | null;
      response_seen: boolean;
    }[];
    unseen: number;
  }> {
    return this.request('/bug-reports/mine');
  }

  async markBugRepliesSeen(): Promise<{ marked: number }> {
    return this.request('/bug-reports/mine/seen', { method: 'POST' });
  }

  async getServerVersion(): Promise<{
    version: string;
    runtime_version?: string | null;
    /** versionCode najnowszego APK; rozróżnia wydania na tym samym runtime. */
    apk_build?: number | null;
    apk_url: string | null;
  }> {
    // /version nie wymaga API key (publiczny endpoint do upgrade discovery), wiec czysty
    // fetch bez naglowkow z request().
    const res = await fetch(`${this.baseUrl}/version`);
    if (!res.ok) {
      throw new ApiError(res.status, `version: HTTP ${res.status}`);
    }
    return res.json();
  }

  // Blacklist
  async listBlacklist(): Promise<BlacklistOut> {
    return this.request('/blacklist');
  }

  async addBlacklist(kind: BlacklistKind, entityId: string): Promise<{ created: boolean }> {
    return this.request(`/blacklist/${kind}/${entityId}`, { method: 'POST' });
  }

  async removeBlacklist(kind: BlacklistKind, entityId: string): Promise<void> {
    await this.request(`/blacklist/${kind}/${entityId}`, { method: 'DELETE' });
  }

  // Watch history
  async upsertProgress(
    sceneId: string,
    body: { position_sec: number; duration_sec?: number; finished?: boolean },
  ): Promise<ProgressOut> {
    return this.request(`/scenes/${sceneId}/progress`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  }

  // Movie progress, mirror upsertProgress dla movies. Backend dodał 2026-05-28.
  async upsertMovieProgress(
    movieId: string,
    body: { position_sec: number; duration_sec?: number; finished?: boolean },
  ): Promise<ProgressOut> {
    return this.request(`/movies/${movieId}/progress`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  }

  async listRecentWatch(limit = 10): Promise<WatchListOut> {
    return this.request(`/watch/recent?limit=${limit}`);
  }

  // ---- Swipe (klipy) ------------------------------------------------------------------
  // Feed: kursor zamiast offsetu (seed + pozycja po kluczu glownym). Pierwsza strona bez
  // kursora dostaje nowy seed z serwera; kolejne ida po `next_cursor`. Kazdy podany klip
  // serwer od razu pamieta jako widziany, wiec nie wraca.
  async getClipFeed(
    params: { cursor?: string | null; seed?: string | null; limit?: number; tags?: string[] } = {},
  ): Promise<ClipFeedPage> {
    const q = new URLSearchParams();
    if (params.cursor) q.set('cursor', params.cursor);
    else if (params.seed) q.set('seed', params.seed);
    q.set('limit', String(params.limit ?? 10));
    // Filtr Edge: tylko klipy z co najmniej jednym z tych tagow.
    if (params.tags?.length) q.set('tags', params.tags.join(','));
    return this.request(`/clips/feed?${q.toString()}`);
  }

  // Paczka zdarzen (co ~5 s / 10 zdarzen / przy zejsciu w tlo). 204, bledy polykamy
  // u wolajacego: telemetria nie moze psuc ogladania.
  async postClipEvents(sessionId: string, events: ClipEventIn[]): Promise<void> {
    await this.request<void>('/clips/events', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, events }),
    });
  }

  /** Bez `q`: najpopularniejsze tagi i nisze. Z `q`: szukanie po calym slowniku tagow. */
  async getClipOnboardingOptions(q?: string): Promise<ClipOnboardingOptions> {
    const path = q && q.trim()
      ? `/clips/onboarding-options?q=${encodeURIComponent(q.trim())}`
      : '/clips/onboarding-options';
    return this.request(path);
  }

  async postClipOnboarding(body: { tags: string[]; niches: string[] }): Promise<ClipAffinityOut> {
    return this.request('/clips/onboarding', { method: 'POST', body: JSON.stringify(body) });
  }

  async getClipAffinity(): Promise<ClipAffinityOut> {
    return this.request('/clips/affinity');
  }

  // „Resetuj moj feed": wagi; z `seen` takze pamiec widzianych (feed od zera).
  async resetClipAffinity(seen = false): Promise<void> {
    await this.request<void>(`/clips/affinity?seen=${seen ? 'true' : 'false'}`, { method: 'DELETE' });
  }

  /** Klipy jednego tworcy (albo tagu/zrodla), najnowsze pierwsze. */
  async listClips(params: {
    creator?: string;
    tag?: string;
    source?: string;
    limit?: number;
    offset?: number;
  }): Promise<ClipListOut> {
    const q = new URLSearchParams();
    if (params.creator) q.set('creator', params.creator);
    if (params.tag) q.set('tag', params.tag);
    if (params.source) q.set('source', params.source);
    q.set('limit', String(params.limit ?? 50));
    q.set('offset', String(params.offset ?? 0));
    return this.request(`/clips?${q.toString()}`);
  }

  async getClipBlacklist(): Promise<{ kind: 'tag' | 'niche' | 'creator'; value: string }[]> {
    return this.request('/clips/blacklist');
  }

  async addClipBlacklist(kind: 'tag' | 'niche' | 'creator', value: string): Promise<void> {
    await this.request<void>(`/clips/blacklist/${kind}/${encodeURIComponent(value)}`, { method: 'POST' });
  }

  async removeClipBlacklist(kind: 'tag' | 'niche' | 'creator', value: string): Promise<void> {
    await this.request<void>(`/clips/blacklist/${kind}/${encodeURIComponent(value)}`, { method: 'DELETE' });
  }
}
