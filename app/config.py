from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    database_url: str = Field(
        default="postgresql+psycopg://goon:goon@localhost:5432/goon",
        validation_alias="DATABASE_URL",
    )
    # Pula polaczen na proces. Domyslne 5 + 10 jak w SQLAlchemy (api). Worker dostaje wiecej
    # w docker-compose (environment workera), bo harmonogram ma 20 watkow i o 05:00 UTC
    # wszystkie sa zajete naraz (GOON-CA 27.11.2026). Limit Postgresa: max_connections 100.
    db_pool_size: int = Field(default=5, validation_alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=10, validation_alias="DB_MAX_OVERFLOW")

    tpdb_api_token: str | None = Field(default=None, validation_alias="TPDB_API_TOKEN")
    tpdb_base_url: str = Field(
        default="https://api.theporndb.net", validation_alias="TPDB_BASE_URL"
    )

    stashdb_api_key: str | None = Field(default=None, validation_alias="STASHDB_API_KEY")
    stashdb_graphql_url: str = Field(
        default="https://stashdb.org/graphql", validation_alias="STASHDB_GRAPHQL_URL"
    )

    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")


    # Sentry observability, pusty DSN = init no-op (devel/local). Cloud free tier
    # 5k errors/mies wystarczy dla 1-user app.
    sentry_dsn: str | None = Field(default=None, validation_alias="SENTRY_DSN")
    sentry_environment: str = Field(default="dev", validation_alias="SENTRY_ENVIRONMENT")
    sentry_traces_sample_rate: float = Field(
        default=0.1, validation_alias="SENTRY_TRACES_SAMPLE_RATE"
    )

    api_keys_raw: str = Field(default="", validation_alias="API_KEYS")
    """Lista API keys oddzielona przecinkami. Pusta = auth wyłączony (tylko dev/local)."""

    # Klucze do endpointow administracyjnych (zgloszenia wszystkich, odpowiedzi, ankieta).
    # Klucz z API_KEYS siedzi w publicznym APK, wiec do nich nie wystarcza. Pusty = te
    # endpointy zamkniete dla wszystkich (poza trybem dev bez API_KEYS).
    admin_api_keys_raw: str = Field(default="", validation_alias="ADMIN_API_KEYS")

    # Sekret podpisu tokenow /proxy (app/api/stream_proxy.py); pusty = API_KEYS. Na prodzie
    # musi byc ustawiony: API_KEYS zawiera klucz z publicznego APK.
    stream_proxy_secret: str = Field(default="", validation_alias="STREAM_PROXY_SECRET")

    # Publiczny adres backendu do absolutnych linkow (ikony serwisow, APK, canonical i sitemap
    # stron SEO). Pusty = API oddaje adresy wzgledne, a strony SEO biora https://goon-foss.org.
    backend_public_url: str = Field(default="", validation_alias="BACKEND_PUBLIC_URL")

    # Wspierajacy (app/api/supporter.py). SUPPORTER_ENABLED=false: apka nie pokazuje ekranu,
    # ale kody i przypinanie urzadzen dzialaja (testy, kody rozdawane recznie). Ceny planow
    # w USD, 0 wylacza plan; "year_plus" to ten sam rok za wyzsza kwote dla chcacych dac
    # wiecej. Platnosc rusza dopiero z kluczem i sekretem operatora oraz BACKEND_PUBLIC_URL
    # (adres dla powiadomien operatora).
    supporter_enabled: bool = Field(default=False, validation_alias="SUPPORTER_ENABLED")
    # Urzadzenia (device id po przecinku), ktore widza ekran mimo wylaczonego przelacznika:
    # podglad przed startem.
    supporter_preview_devices_raw: str = Field(
        default="", validation_alias="SUPPORTER_PREVIEW_DEVICES"
    )
    supporter_year_usd: float = Field(default=5, validation_alias="SUPPORTER_YEAR_USD")
    supporter_year_plus_usd: float = Field(default=10, validation_alias="SUPPORTER_YEAR_PLUS_USD")
    supporter_lifetime_usd: float = Field(default=20, validation_alias="SUPPORTER_LIFETIME_USD")
    supporter_max_devices: int = Field(default=3, validation_alias="SUPPORTER_MAX_DEVICES")
    supporter_return_url: str = Field(default="", validation_alias="SUPPORTER_RETURN_URL")
    nowpayments_api_key: str = Field(default="", validation_alias="NOWPAYMENTS_API_KEY")
    nowpayments_ipn_secret: str = Field(default="", validation_alias="NOWPAYMENTS_IPN_SECRET")
    # Analityka i weryfikacja Google na stronach SEO (app/api/seo.py).
    goon_gtm_id: str = Field(default="", validation_alias="GOON_GTM_ID")
    goon_ga4_id: str = Field(default="", validation_alias="GOON_GA4_ID")
    goon_gsc_verify: str = Field(default="", validation_alias="GOON_GSC_VERIFY")
    goon_gsc_file: str = Field(default="", validation_alias="GOON_GSC_FILE")

    allowed_app_sig_hashes_raw: str = Field(default="", validation_alias="ALLOWED_APP_SIG_HASH")
    """Whitelist SHA256 (hex) podpisów APK akceptowane przez backend. Każdy request mobile
    wysyła `X-App-Signature` z hashem signing certu (PackageManager.GET_SIGNING_CERTIFICATES).
    Pusta = check wyłączony (dev/wstępny rollout). Lista = comma-separated lowercase hex.
    Re-packaging APK innym keystorem zmienia hash → 403."""

    auto_merge_threshold: float = 0.92
    review_threshold: float = 0.75
    fingerprint_hamming_max: int = 5
    date_window_days: int = 7

    # Skip ingestu clip-store (ManyVids/IWantClips/Clips4Sale/...) z canonical source,
    # to permanentne orphany (free tubes nie hostują), ~56% ingestu TPDB/StashDB.
    # False = wciągaj jak dawniej. Tube'y z clip-store studiem NIE są skipowane (mają playback).
    skip_clip_store: bool = Field(default=True, validation_alias="GOON_SKIP_CLIP_STORE")

    # Minimalny duration sceny z tube/scraper przy ingescie, <N s = trailer/teaser/preview.
    # 0 = wyłączony. Nieznany duration nie jest wycinany. NIE dotyczy canonical (TPDB/StashDB).
    min_ingest_duration_sec: int = Field(default=180, validation_alias="GOON_MIN_INGEST_DURATION_SEC")

    # APScheduler (M5). Każdy 0/None = job wyłączony.
    sched_tpdb_hours: int = Field(default=6, validation_alias="GOON_SCHED_TPDB_HOURS")
    sched_stashdb_hours: int = Field(default=6, validation_alias="GOON_SCHED_STASHDB_HOURS")
    sched_performer_driven_hours: int = Field(
        default=12, validation_alias="GOON_SCHED_PERFORMER_DRIVEN_HOURS"
    )
    sched_performer_driven_top_n: int = Field(
        default=20, validation_alias="GOON_SCHED_PERFORMER_DRIVEN_TOP_N"
    )
    # Continuous worker. interval=15s + max_instances=1 + coalesce=True ⇒ effective rate
    # = max(15, real_tick_duration). Real tick ~50-80s przy full coverage. Set to 0 to disable.
    sched_performer_continuous_seconds: int = Field(
        default=15, validation_alias="GOON_SCHED_PERFORMER_CONTINUOUS_SECONDS"
    )
    sched_performer_continuous_refresh_days: int = Field(
        default=30, validation_alias="GOON_SCHED_PERFORMER_CONTINUOUS_REFRESH_DAYS"
    )
    # Movie ingest, paradisehill (primary) + dooplay mirrory (mangoporn/streamporn/
    # pandamovies). Każdy connector zapisuje swój `Source` i robi delta od ostatniego
    # successful run. Set to 0 to disable. Domyślnie 24h: movie sites rosną wolniej
    # niż tube'y (~5-30 nowych dziennie), nie ma sensu wymiatać częściej.
    sched_movie_ingest_hours: int = Field(
        default=24, validation_alias="GOON_SCHED_MOVIE_INGEST_HOURS"
    )
    # Browse-latest scheduler: freshporno/porn00/pornxp newest scenes.
    # 6h cadence (zmiana z 24h 2026-05-20): user reportował brak Brazzers Exxtra po
    # 15-05. Root cause był 2-fold: (1) freshporno publikuje sceny w ciągu dnia, 24h
    # cadence łapie tylko te do 05:30 UTC; (2) meta_content/release_date bug osobno.
    # 6h = 4 runs/dzień = każda freshporno scena zaingestowana w ciągu ~6h od publik.
    sched_browse_latest_hours: int = Field(
        default=6, validation_alias="GOON_SCHED_BROWSE_LATEST_HOURS"
    )
    sched_browse_latest_max_pages: int = Field(
        default=5, validation_alias="GOON_SCHED_BROWSE_LATEST_MAX_PAGES"
    )
    # Deep-crawl (Faza 2a), pełne katalogi browse-tube'ów (porndoe ~62k itd.), nie tylko
    # top-N. Round-robin po tube'ach, wznawialny kursor (app/_state/deepcrawl_state.json).
    # 0 = wyłączony. 60 stron/run × ~31 scen ≈ 1860 scen/run (~22 min, hard-timeout 1h).
    sched_deep_crawl_hours: int = Field(default=1, validation_alias="GOON_SCHED_DEEP_CRAWL_HOURS")
    deep_crawl_pages_per_run: int = Field(default=60, validation_alias="GOON_DEEP_CRAWL_PAGES_PER_RUN")
    deepcrawl_state_path: str = Field(default="", validation_alias="GOON_DEEPCRAWL_STATE_PATH")
    # Duplikaty, ktore przepuscil resolver: cztery strategie po kolei w jednym zadaniu
    # (jobs._job_dedup). Osobno startowaly razem o 05:00 i 17:00 i rownolegle scalaly te
    # same sceny. Opis strategii w docstringu zadania. 0 = off.
    sched_dedup_hours: int = Field(default=12, validation_alias="GOON_SCHED_DEDUP_HOURS")
    # Sprzatanie martwych zrodel sxyprn i eporner (app/scheduler/dead_reap.py): co N godzin
    # porcja zywych zrodel na serwis, polowa z ostatnich 30 dni. 0 = off.
    sched_dead_reap_hours: int = Field(default=6, validation_alias="GOON_SCHED_DEAD_REAP_HOURS")
    dead_reap_per_origin: int = Field(default=1500, validation_alias="GOON_DEAD_REAP_PER_ORIGIN")
    # Blacklista zdegenerowanych phashy, wartości dzielonych przez ≥10 scen (zaślepka,
    # czarna klatka, intro studia). Audyt 2026-07-27: 73 takie wartości przy 4375
    # scenach, rekordzistka przy 892 scenach o 892 różnych tytułach. Tube może zacząć
    # serwować zaślepkę w dowolnym momencie, stąd cyklicznie. 24h. 0 = off.
    sched_phash_blacklist_hours: int = Field(
        default=24, validation_alias="GOON_SCHED_PHASH_BLACKLIST_HOURS"
    )
    # Doliczanie phasha scenom, które mają zapisaną miniaturkę, ale nie mają odcisku.
    # Audyt 2026-08-13: phash miało tylko 37,8% grywalnych scen, bo liczą go WYŁĄCZNIE
    # niektóre konektory przy ingeście (xvideos 1,8%, xnxx 1,4%, eporner 1,0%, przy
    # ~100% pokryciu miniaturką). Bez odcisku dedup nie ma czym skleić duplikatów, patrz
    # zgłoszenie 9d272101. Job leci często i małymi paczkami, bo to pobrania z cudzych
    # CDN-ów, patrz throttling w `app/scheduler/phash_backfill.py`. 0 = off.
    # 800 co 15 min = ~3200/h, czyli ~3 dni na nadrobienie 239 tys. zaległości. Paczka
    # 400 zajmuje ~22 s (4 wątki), więc realnie worker śpi prawie cały ten czas, a
    # pobrania rozkładają się na kilkanaście różnych CDN-ów, nie na jeden host.
    sched_phash_backfill_minutes: int = Field(
        default=15, validation_alias="GOON_SCHED_PHASH_BACKFILL_MINUTES"
    )
    sched_phash_backfill_batch: int = Field(
        default=800, validation_alias="GOON_SCHED_PHASH_BACKFILL_BATCH"
    )
    # Doliczanie brakujacej dlugosci scen (patrz app/models/duration_backfill_queue.py).
    # 500 stron co 5 min to ~144 tys. dziennie, wiec kolejka 846 tys. schodzi w ok. 6 dni.
    # To ~1,7 zapytania na sekunde rozlozone na trzy duze tuby, czyli ruch, ktorego one
    # nie zauwaza. Job ma 30-minutowy limit, a paczka schodzi w ok. 3 min, wiec z zapasem.
    sched_duration_backfill_minutes: int = Field(
        default=5, validation_alias="GOON_SCHED_DURATION_BACKFILL_MINUTES"
    )
    sched_duration_backfill_batch: int = Field(
        default=500, validation_alias="GOON_SCHED_DURATION_BACKFILL_BATCH"
    )
    # Próg ciszy dla konektorów FILMOWYCH. Wcześniej filmy nie były pokryte watchdogiem
    # w ogóle, streamporn.vip stał 23 dni i nic nie krzyknęło. Filmy ingestujemy
    # codziennie, więc 72h to bezpieczny margines na jeden nieudany cykl.
    ingest_watchdog_movie_max_age_hours: int = Field(
        default=72, validation_alias="GOON_INGEST_WATCHDOG_MOVIE_MAX_AGE_HOURS"
    )
    # Śmieciowi performerzy, kategorie i studia podszywające się pod osoby („Creampie",
    # „Natural tits", „Brazzers"). Audyt 2026-07-27: 277 rekordów, 33 784 przypisania.
    # Odrastają, bo tube-search dokleja performera po jednym tokenie. 24h. 0 = off.
    sched_junk_performers_hours: int = Field(
        default=24, validation_alias="GOON_SCHED_JUNK_PERFORMERS_HOURS"
    )
    # Przycinanie ogona tagow rule34video (tagowanie booru: nazwy postaci/serii).
    # 356 scen wnosilo 1112 tagow do WSPOLNEJ listy, 602 z nich uzyte raz. 24h. 0 = off.
    sched_tag_tail_trim_hours: int = Field(
        default=24, validation_alias="GOON_SCHED_TAG_TAIL_TRIM_HOURS"
    )
    # Ingest freshness watchdog, alert do Sentry gdy aktywny tube (origin
    # tube:<sitetag>) przestał dawać nowe sceny > próg. Łapie zamrożenie
    # pojedynczego origin, którego globalny monitor (jeden Source "tube-scraper") nie
    # widzi (np. freshporno browse z rotującego roota, report 14f3a655). 6h cadence
    # (po browse-latest). Każdy 0/None = wyłączony.
    sched_ingest_watchdog_hours: int = Field(
        default=6, validation_alias="GOON_SCHED_INGEST_WATCHDOG_HOURS"
    )
    # Próg dla browse-scraperów (ALL_BROWSE_SCRAPERS), crawlowane raz dziennie z
    # listingu, więc 48h ciszy = anomalia.
    ingest_watchdog_max_age_hours: int = Field(
        default=48, validation_alias="GOON_INGEST_WATCHDOG_MAX_AGE_HOURS"
    )
    # Próg dla performer-driven search-scraperów (ALL_DIRECT_SCRAPERS), kadencja jest
    # nierówna (continuous queue ~30d refresh per performer, ingest orphan-heavy), więc
    # 48h dawałoby false-positivy. 7d (168h): healthy search-tuby obserwowane <6h świeżości
    # (continuous tick hituje wszystkie tuby per performer), zamrożone ≥73h → ~28× margines.
    ingest_watchdog_search_max_age_hours: int = Field(
        default=168, validation_alias="GOON_INGEST_WATCHDOG_SEARCH_MAX_AGE_HOURS"
    )
    # TPDB movie enrichment, wzbogaca filmy obsadą + kategoriami (tagi) + studiem +
    # reżyserem, plus kanoniczny TPDB UUID do dedupu mirrorów. paradisehill (primary)
    # prawie nie ma obsady, więc to domyka największą lukę zakładki movies. Batch
    # najświeższych GRYWALNYCH filmów bez obsady/studia per run; 6h cadence. 0 = off.
    sched_tpdb_movie_enrich_hours: int = Field(
        default=6, validation_alias="GOON_SCHED_TPDB_MOVIE_ENRICH_HOURS"
    )
    tpdb_movie_enrich_batch: int = Field(
        default=200, validation_alias="GOON_TPDB_MOVIE_ENRICH_BATCH"
    )
    # Taxonomy scene_count refresh, przelicza denormalizowane liczniki scen na
    # tags/performers/studios (hot-path /tags|/performers|/studios|/favorites czyta
    # gotową kolumnę zamiast agregować 6.3M scene_tags per-request). 3h cadence,
    # counts do tego stale, dla sortu "popular" + badge "(N)" bez znaczenia. 0 = off.
    sched_taxonomy_counts_hours: int = Field(
        default=3, validation_alias="GOON_SCHED_TAXONOMY_COUNTS_HOURS"
    )
    # Sceny chowane filtrem tresci 'lgbt' (content_filter_scenes, app/content_filters.py): nowe
    # sceny co tyle minut (ulamek sekundy), calosc co godzine (ok. 25 s). Nowa scena z tagiem
    # z grupy bez slowa w tytule jest widoczna najwyzej tyle minut. 0 = off.
    sched_content_filter_scenes_minutes: int = Field(
        default=5, validation_alias="GOON_SCHED_CONTENT_FILTER_SCENES_MINUTES"
    )

    # Hetzner Cloud bandwidth monitor, read-only API token (Security → API Tokens
    # w panelu Hetzner Cloud). Bez tokenu monitor wyłączony (warning w log).
    # Free traffic per server: CX22=20TB, CPX21=20TB itd. Overage = €1/TB.
    hetzner_api_token: str | None = Field(default=None, validation_alias="HETZNER_API_TOKEN")
    hetzner_server_id: int | None = Field(default=None, validation_alias="HETZNER_SERVER_ID")
    # Alert thresholds (% of included_traffic), Sentry severity levels.
    hetzner_alert_info_pct: int = Field(default=50, validation_alias="HETZNER_ALERT_INFO_PCT")
    hetzner_alert_warning_pct: int = Field(default=80, validation_alias="HETZNER_ALERT_WARNING_PCT")
    hetzner_alert_error_pct: int = Field(default=95, validation_alias="HETZNER_ALERT_ERROR_PCT")
    # Cadence sprawdzania transferu (godziny). 0/None = monitor wyłączony. Domyślnie 6h
    # (transfer rośnie wolno; częściej bez sensu). Działa tylko gdy ustawiony token+id.
    sched_hetzner_monitor_hours: int = Field(
        default=6, validation_alias="GOON_SCHED_HETZNER_MONITOR_HOURS"
    )

    # Source ranking (Sites screen), przelicz source_stats (freshness/richness/health
    # per origin). 0/None = wyłączone. Domyślnie 6h (richness to ciężki agregat po
    # ~2M live playback_sources; częściej bez sensu, dane zmieniają się powoli).
    sched_source_stats_hours: int = Field(
        default=6, validation_alias="GOON_SCHED_SOURCE_STATS_HOURS"
    )

    # Klipy do feedu Swipe (RedGifs): godzinny run globalnego „najnowsze", N stron po
    # 100 (RedGifs publikuje kilkaset klipów na godzinę). 0 = wyłączony. Backfill po
    # niszach ręcznie: `python -m scripts.clips_backfill_redgifs`.
    sched_clips_hours: int = Field(default=1, validation_alias="GOON_SCHED_CLIPS_HOURS")
    clips_latest_pages: int = Field(default=5, validation_alias="GOON_CLIPS_LATEST_PAGES")
    # Konserwacja feedu Swipe raz na dobę: decay wag afiniczności (×0,97), retencja
    # zdarzeń (90 dni), reaper martwych plików (HEAD na 2000 najdawniej sprawdzanych).
    sched_clips_maintenance_hours: int = Field(
        default=24, validation_alias="GOON_SCHED_CLIPS_MAINTENANCE_HOURS"
    )
    # Osobny reaper martwych klipow co godzine. Sama konserwacja (2000/dobe) nie nadazala:
    # 68 tys. nowych klipow tygodniowo, a ~3% zywych w feedzie dawalo juz 403 (czarne
    # ekrany w Edge, 2026-10-02). 1000/h = pelny obieg katalogu w okolo tydzien.
    sched_clips_reap_hours: int = Field(default=1, validation_alias="GOON_SCHED_CLIPS_REAP_HOURS")
    clips_reap_batch: int = Field(default=1000, validation_alias="GOON_CLIPS_REAP_BATCH")
    # Feed podaje tylko klipy do tej długości (RedGifs p90 = 60 s; dłuższe to nie „swipe").
    clips_feed_max_duration_sec: int = Field(default=120, validation_alias="GOON_CLIPS_FEED_MAX_DURATION_SEC")

    # Bright Data ISP proxy (stałe IP od ISP, rozliczane ryczałtem NIE per-GB),
    # używany do ingestu HTML (scrape) tubów które blokują VPS IP twardym Cloudflare
    # 403 nawet z browser-TLS (superporn). Streamu i tak nie ruszamy proxy (tokeny CDN
    # IP-bound). Format env: `host:port:user:pass` (panel Bright Data). Pusty = brak.
    brightdata_proxy_raw: str = Field(default="", validation_alias="BRIGHTDATA_PROXY_URL")

    @property
    def brightdata_proxy_url(self) -> str | None:
        """`host:port:user:pass` → `http://user:pass@host:port` dla curl_cffi/httpx.
        None gdy nieustawiony lub w złym formacie."""
        parts = self.brightdata_proxy_raw.split(":")
        if len(parts) != 4 or not all(parts):
            return None
        host, port, user, pwd = parts
        return f"http://{user}:{pwd}@{host}:{port}"

    @property
    def api_keys(self) -> set[str]:
        return {k.strip() for k in self.api_keys_raw.split(",") if k.strip()}

    @property
    def supporter_preview_devices(self) -> set[str]:
        return {d.strip() for d in self.supporter_preview_devices_raw.split(",") if d.strip()}

    @property
    def admin_api_keys(self) -> set[str]:
        return {k.strip() for k in self.admin_api_keys_raw.split(",") if k.strip()}

    @property
    def auth_enabled(self) -> bool:
        return bool(self.api_keys)

    @property
    def allowed_app_sig_hashes(self) -> set[str]:
        return {
            h.strip().lower().replace(":", "")
            for h in self.allowed_app_sig_hashes_raw.split(",")
            if h.strip()
        }

    @property
    def app_sig_check_enabled(self) -> bool:
        return bool(self.allowed_app_sig_hashes)


@lru_cache
def get_settings() -> Settings:
    return Settings()
