import type { RouteProp } from '@react-navigation/native';
import { useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useEvent, useEventListener } from 'expo';
import * as Haptics from 'expo-haptics';
import * as ScreenOrientation from 'expo-screen-orientation';
import { useVideoPlayer, VideoView, type VideoPlayer, type VideoSource } from 'expo-video';
import * as Clipboard from 'expo-clipboard';
import { CastControl, useCastAvailable } from '../components/CastControl';
import { Thumb } from '../components/Thumb';
import { pickCastTarget } from '../lib/cast';
import { setLastPlayback } from '../lib/lastPlayback';
import { allowScreenOff, keepScreenOn } from '../lib/keepAwake';
import { usePreferences } from '../PreferencesContext';
import React from 'react';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { ActivityIndicator, Alert, Animated, AppState, BackHandler, FlatList, LayoutChangeEvent, Pressable, StatusBar, StyleSheet, Text, View } from 'react-native';
import { Gesture, GestureDetector } from 'react-native-gesture-handler';
import { useClient } from '../ClientContext';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import type { SceneOut, StreamLink } from '../types';
import { PAGE_MODE_ORIGINS } from '../lib/pageMode';
import { finishAttempt } from '../lib/playAttempt';
import { rememberProxyMode } from '../lib/proxyMode';
import { DESKTOP_UA } from '../lib/hosterCommon';
import { PHONE_RESOLVERS } from '../lib/phoneResolvers';
import { isFreeRotation } from '../lib/tablet';
import { clock, durationLabel } from '../lib/formatDuration';
import { useTip } from '../lib/tips';
import { useMarkSourceBroken, isBlockedNetworkError, isGoneError, videoBufferOptions, type RouteParams } from './player/common';
import { styles } from './player/styles';
import { EmbedWebViewPlayer } from './player/EmbedWebViewPlayer';

const VIDEO_EXT_RE = /\.(mp4|m3u8|mpd|webm|ts|mov)(?:[?/#]|$)/i;
// Przycisk dopasowania obrazu przechodzi po kolei: caly kadr, przyciety, rozciagniety.
const FIT_ORDER = ['contain', 'cover', 'fill'] as const;
const FIT_LABEL = { contain: 'Fit', cover: 'Zoom', fill: 'Stretch' } as const;
// Odliczanie do nastepnego filmu po koncu sceny (Settings → Autoplay next video).
const UP_NEXT_COUNTDOWN_SEC = 6;
// Limit na pierwsza klatke (patrz stallEvent w NativeVideoPlayer). p90 startu wolnych zrodel
// to ok. 17 s (8kporner, supjav, 22.11.2026), wiec 30 s nie ucina sprawnych.
const STALL_MS = 30_000;
const STALL_MESSAGE = 'The video did not start within 30 seconds.';
const PLAYER_PAGE_RE = /(?:\/player\/|\/embed\/|\/e\/|\.php(?:[?/#]|$))/i;

/** Strona playera (embed, .php) idzie do WebView, wszystko inne gra natywnie. */
function detectMode(url: string): 'video' | 'webview' {
  return !VIDEO_EXT_RE.test(url) && PLAYER_PAGE_RE.test(url) ? 'webview' : 'video';
}

/** Zrodlo, ktore naprawde gra: po re-resolve albo zmianie jakosci to juz nie `url` z trasy. */
type PlayingSource = {
  source: VideoSource;
  uri: string;
  /** Naglowki z resolve (bez zastepczych UA/Referer z refererHost), do decyzji o Cast. */
  headers?: Record<string, string>;
  /** Proxy tego samego pliku, dla Chromecasta, gdy plik wymaga Referera. */
  proxyUrl?: string;
};

/** Bramka na konstruowanie playera.
 *
 * `new VideoPlayer(...)` w expo-video BEZWARUNKOWO wola w `init` startService dla
 * androidx.media3 MediaSessionService (VideoPlayer.kt:233), a Android od 8.0 zabrania
 * startu zwyklego serwisu z tla. Efekt: gdy ekran playera zamontuje sie, kiedy apka
 * jest juz w tle (user wyszedl w trakcie resolve albo system wznowil stos ekranow),
 * konstruktor rzuca IllegalStateException i uzytkownik dostaje ekran bledu zamiast
 * wideo. GOON-12: 63 wystapienia, 28 osob, wszystkie z in_foreground=false.
 *
 * Nie da sie tego wylaczyc konfiguracja, wiec po prostu nie tworzymy playera, dopoki
 * nie jestesmy na wierzchu. Hookow nie da sie warunkowac, stad osobny komponent.
 * Bramka dziala TYLKO przy montowaniu: gdy player juz istnieje, zejscie w tlo jest
 * bezpieczne (serwis jest zbindowany) i odtwarzania nie przerywamy.
 */
export function PlayerScreen() {
  const [foreground, setForeground] = React.useState(
    () => AppState.currentState === 'active',
  );
  React.useEffect(() => {
    if (foreground) return;
    const sub = AppState.addEventListener('change', (next) => {
      if (next === 'active') setForeground(true);
    });
    return () => sub.remove();
  }, [foreground]);

  if (!foreground) {
    return (
      <View style={gateStyles.wait}>
        <ActivityIndicator color="#fff" />
      </View>
    );
  }
  return <PlayerScreenActive />;
}

const gateStyles = StyleSheet.create({
  wait: { flex: 1, backgroundColor: '#000', alignItems: 'center', justifyContent: 'center' },
});

function PlayerScreenActive() {
  const route = useRoute<RouteProp<RootStackParamList, 'Player'>>();
  const params = route.params as RouteParams;
  const mode = params.mode ?? detectMode(params.url);

  // Auto-obrót: domyślnie odblokowany (oglądanie w poziomie). Gdy user go wyłączy
  // (Settings → Playback), player zostaje w pionie, telefon leżący płasko na stole
  // nie skacze między orientacjami (bug-report 55da1c3f). Przycisk pełnego ekranu dalej
  // pozwala wejść w poziom ręcznie, więc wyłączenie nie odbiera funkcji.
  // Tablet i telewizor: obrot jest odblokowany od startu aplikacji (src/lib/tablet.ts), a player
  // go nie rusza. Kazda zmiana blokady w trakcie filmu przebudowywala aktywnosc i ubijala
  // odtwarzacz, a na telewizorze blokada pionu przy wyjsciu obracala caly interfejs.
  const { autoRotate } = usePreferences();
  React.useEffect(() => {
    if (isFreeRotation()) {
      return () => {
        ScreenOrientation.unlockAsync().catch(() => {});
      };
    }
    if (autoRotate) ScreenOrientation.unlockAsync().catch(() => {});
    else {
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    }
    return () => {
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    };
  }, [autoRotate]);

  if (mode === 'webview') return <EmbedWebViewPlayer params={params} />;
  return <NativeVideoPlayer params={params} />;
}

function NativeVideoPlayer({ params }: { params: RouteParams }) {
  const client = useClient();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Player'>>();
  // Marginesy systemowe. Od Androida 15 apka rysuje pod paskiem nawigacji, wiec dolny
  // pasek sterowania z `bottom: 0` ladowal POD trzema przyciskami systemowymi i scrubber
  // znikal (zgloszenie 386ef7ab, Galaxy S25 / Android 16, nawigacja przyciskami).
  // Z gestami dolny margines to kilka dp, z przyciskami ~48 dp; w poziomie pasek
  // przyciskow siedzi z boku, stad tez lewy i prawy.
  const insets = useSafeAreaInsets();
  const { url, sceneId, origin: playOrigin, resolvePageUrl, entityKind, durationSec, refererHost, title, fallbackEmbedUrl, headers: paramHeaders, fallbackProxyUrl } = params;
  const { doubleTapSeekSec, videoFit, setVideoFit, autoplayNext, videoBuffer } = usePreferences();
  // Gesty powstaja raz (useMemo), wiec krok podwojnego tapniecia czytaja przez ref.
  const doubleTapSecRef = React.useRef(doubleTapSeekSec);
  React.useEffect(() => {
    doubleTapSecRef.current = doubleTapSeekSec;
  }, [doubleTapSeekSec]);
  // Pokaz sterowanie i licz jego chowanie od nowa (wypelniane nizej, przy liczniku).
  const pokeControlsRef = React.useRef<() => void>(() => {});
  // Skad przyszedl adres, do telemetrii; ponowne rozwiazanie w tym samym ekranie dopisuje '-re'.
  const viaRef = React.useRef(params.via || 'other');
  const { markBroken, canMark, busy: markBusy } = useMarkSourceBroken(params);
  // 'movie' → /movies/{id}/progress, 'scene' (default) → /scenes/{id}/progress.
  const upsertProgress = React.useCallback(
    (body: { position_sec: number; duration_sec?: number; finished?: boolean }) =>
      entityKind === 'movie'
        ? client.upsertMovieProgress(sceneId, body)
        : client.upsertProgress(sceneId, body),
    [client, sceneId, entityKind],
  );

  const source: VideoSource = React.useMemo(() => {
    // Backend dostarczone headers (Referer + UA z extractor) mają precedencję,
    // CDN binduje URL do konkretnego Referera embed page'a (np. watchporn.to dla
    // 0dayxx scen). Bez tego CDN zwraca 410.
    if (paramHeaders) {
      return { uri: url, headers: paramHeaders };
    }
    // Legacy fallback: stary path z refererHost (proxy URL nie wymaga headers).
    const hdr: Record<string, string> = { 'User-Agent': DESKTOP_UA };
    if (refererHost) {
      hdr['Referer'] = refererHost.startsWith('http') ? refererHost : `https://${refererHost}/`;
    }
    return { uri: url, headers: hdr };
  }, [url, refererHost, paramHeaders]);

  const player = useVideoPlayer(source, (p) => {
    p.loop = false;
    // Start wyciszony, dźwięk dopiero po tapnięciu przycisku (UX request 2026-06-07).
    // Dodatkowo: muted autoplay nie wymaga audio-focus, więc nie ucisza muzyki usera
    // przy podglądzie i nie zaskakuje głośnym startem.
    p.muted = true;
    p.play();
  });
  // Co gra teraz. Odnowienie po bledzie, kopiowanie linku i Cast braly `url` z trasy, wiec
  // po re-resolve albo zmianie jakosci ladowaly pierwotny, czesto martwy adres (przeglad kodu
  // 2.11.2026). Kazda podmiana idzie przez replaceSource; ref dla efektow, stan dla renderu.
  const playingRef = React.useRef<PlayingSource>({
    source,
    uri: url,
    headers: paramHeaders,
    proxyUrl: fallbackProxyUrl,
  });
  const [playing, setPlaying] = React.useState<PlayingSource>(playingRef.current);
  // Udawany blad po limicie startu (patrz rawStatusEvent nizej). Kazda podmiana zrodla go
  // zdejmuje: prawdziwy status zostaje 'loading', wiec player moze nie wyslac nowego zdarzenia,
  // a bez tego ekran wisialby na "Reconnecting…".
  const [stallEvent, setStallEvent] = React.useState<{
    status: 'error';
    error: { message: string };
  } | null>(null);
  const replaceSource = React.useCallback(
    (next: PlayingSource) => {
      setStallEvent(null);
      player.replace(next.source);
      playingRef.current = next;
      setPlaying(next);
    },
    [player],
  );
  // Chromecast. `pickCastTarget` oddaje null dla źródeł bez adresu pliku (WebView),
  // wtedy przycisku nie ma w ogóle. Samą obsługę montujemy dopiero, gdy `useCastAvailable`
  // potwierdzi Play Services: jej hooki subskrybują natywne zdarzenia i bez GMS wywracają
  // ekran (zob. komentarz w `CastControl`).
  const castTarget = React.useMemo(
    () =>
      pickCastTarget({
        url: playing.uri,
        mode: params.mode,
        headers: playing.headers,
        fallbackProxyUrl: playing.proxyUrl,
      }),
    [playing, params.mode],
  );
  const castAvailable = useCastAvailable();
  const onCastStarted = React.useCallback(() => {
    // Telefon przestaje pobierać, gdy gra telewizor. Inaczej lecą dwa strumienie naraz,
    // a przy źródłach z limitem połączeń drugi po prostu pada.
    try {
      player.pause();
    } catch {
      // Player mógł już zostać zwolniony przy wyjściu z ekranu.
    }
  }, [player]);

  const [muted, setMuted] = React.useState(true);
  const toggleMute = React.useCallback(() => {
    const next = !player.muted;
    // Glosnosc sciagnieta gestem do zera: samo odciszenie dalej byloby cisza.
    if (!next && player.volume < 0.05) player.volume = 0.5;
    player.muted = next;
    setMuted(next);
    pokeControlsRef.current();
  }, [player]);

  // Kopiuj link odtwarzanego wideo (direct CDN / embed hostera) do schowka, user może
  // wrzucić do VLC/MX/przeglądarki albo udostępnić (zgłoszenie 07-10).
  const copyLink = React.useCallback(async () => {
    pokeControlsRef.current();
    try {
      await Clipboard.setStringAsync(playingRef.current.uri);
      Alert.alert(
        'Link copied',
        'The video link is on your clipboard. Paste it into a browser or a player like VLC or MX Player.',
      );
    } catch {
      // ignore
    }
  }, []);

  // Zmiana jakości BEZ wychodzenia z playera (user-request 89845707). Podmieniamy
  // źródło i wracamy na tę samą pozycję, replace() resetuje czas, więc zapisujemy go
  // przed podmianą i przywracamy po załadowaniu.
  const qualityLinks = params.qualityLinks;
  const [qualityOpen, setQualityOpen] = React.useState(false);
  const [activeQuality, setActiveQuality] = React.useState<string | null>(null);
  const switchQuality = React.useCallback(
    (q: NonNullable<RouteParams['qualityLinks']>[number]) => {
      setQualityOpen(false);
      let at = 0;
      try { at = player.currentTime || 0; } catch { at = 0; }
      try {
        replaceSource({
          source: q.headers ? { uri: q.url, headers: q.headers } : q.url,
          uri: q.url,
          headers: q.headers,
          proxyUrl: q.proxyUrl,
        });
        setActiveQuality(q.label);
        setTimeout(() => {
          try {
            if (at > 1) player.currentTime = at;
            player.play();
          } catch {
            // player zdążył się rozmontować, nic nie robimy
          }
        }, 600);
      } catch {
        // ignore
      }
    },
    [player, replaceSource],
  );

  const rawStatusEvent = useEvent(player, 'statusChange', { status: player.status });
  // Limit startu (22.11.2026): expo-video nie ma wlasnego, a strumien, ktory ledwo kapie,
  // trzymal kolko ladowania bez konca i bez sladu w telemetrii. Po STALL_MS bez pierwszej
  // klatki udajemy blad ExoPlayera, wiec dalej idzie ten sam lancuch co przy prawdziwym
  // bledzie (ponowne rozwiazanie, proxy, strona, na koncu "Playback failed" i zdarzenie
  // 'stall'). Nowe zdarzenie playera (np. po podmianie zrodla) zdejmuje udawany blad.
  React.useEffect(() => {
    setStallEvent(null);
  }, [rawStatusEvent]);
  const statusEvent = (stallEvent ?? rawStatusEvent) as typeof rawStatusEvent;
  const status = statusEvent?.status ?? player.status;
  // Gesty odtwarzacza: karta na srodku (bez obrysu, sterowanie i tak sie chowa), gdy wideo
  // ruszylo. Zatrzask, bo przy doladowaniu status wraca na 'loading' i karta by znikala.
  const playedOnceRef = React.useRef(false);
  if (status === 'readyToPlay') playedOnceRef.current = true;
  // Wiekszy bufor do przodu: skok w obrebie pobranego kawalka bez ladowania. Dopiero po
  // starcie, bo ustawiony przy tworzeniu playera kazal czekac na 25 s wideo przed pierwsza
  // klatka (zob. videoBufferOptions). Tylko tu, nie w Edge (dwa playery naraz i pamiec).
  const bufferSetRef = React.useRef<VideoPlayer | null>(null);
  React.useEffect(() => {
    if (status !== 'readyToPlay' || bufferSetRef.current === player) return;
    bufferSetRef.current = player;
    const buf = videoBufferOptions(videoBuffer);
    if (!buf) return;
    try {
      player.bufferOptions = buf;
    } catch {
      // player zdazyl sie rozmontowac
    }
  }, [status, player, videoBuffer]);
  useTip('player', null, { enabled: playedOnceRef.current, delayMs: 2500 });
  const playerError = statusEvent?.error;
  const errorGone = isGoneError(playerError?.message);
  const errorBlocked = !errorGone && isBlockedNetworkError(playerError?.message);
  const playingEvent = useEvent(player, 'playingChange', { isPlaying: player.playing });
  const isPlaying = playingEvent?.isPlaying ?? player.playing;

  // Ekran nie gaśnie w trakcie odtwarzania (bug-reports fcbaa933 / c40fb79f). Wake-lock
  // TYLKO gdy realnie gra, przy pauzie ekran ma gasnąć normalnie, żeby nie trzymać
  // wybudzenia gdy user odłożył telefon.
  React.useEffect(() => {
    if (isPlaying) keepScreenOn();
    else allowScreenOff();
  }, [isPlaying]);
  React.useEffect(() => allowScreenOff, []); // unmount → zawsze zwolnij

  // Zapis kontekstu odtwarzania → BugReportFAB dokleja go do zgłoszeń (który serwer/host,
  // pozycja, ostatni błąd) bez pytania usera. Aktualizowany na zmianę źródła i statusu.
  React.useEffect(() => {
    let host: string | undefined;
    try {
      host = new URL(playing.uri).host;
    } catch {
      // niepełny URL, pomijamy host
    }
    let pos: number | undefined;
    try {
      pos = Math.round(player.currentTime || 0);
    } catch {
      // player disposed, pomijamy
    }
    setLastPlayback({
      origin: playOrigin,
      host,
      mode: (params.mode as string | undefined) || 'video',
      positionSec: pos,
      error: status === 'error' ? playerError?.message?.slice(0, 80) : undefined,
    });
  }, [playing, playOrigin, status, playerError, player, params.mode]);

  // Auto-fallback na WebView gdy native ExoPlayer dostanie błąd, a backend dostarczył
  // embed URL. Najczęstsza przyczyna: IP-bound CDN URL (luluvids/iceyfile/tnmr),
  // backend extracted z VPS IP, mobile dostaje 403. WebView fetch'uje URL we własnym
  // kontekście strony (cookies, Chrome JA3, IP w session) → działa.
  // Fallback chain (na error):
  //   1. direct CDN URL z headers, preferred (0 VPS bandwidth)
  //   2. → proxy URL (VPS re-fetchuje, streamuje do mobile), gdy CDN IP-bound
  //   3. → WebView z embed URL, gdy ExoPlayer w ogóle nie radzi sobie z formatem
  // Każdy step ma osobną ref żeby nie loopować.
  const didFallbackProxyRef = React.useRef(false);
  const didFallbackWebViewRef = React.useRef(false);
  // Re-resolve dla IP-bound tubów (sxyprn/eporner/fpoxxx): token jest bound do IP
  // które pobrało stronę; jeśli IP się zmieniło (CGNAT/przełączenie sieci) albo token
  // wygasł, native player pada na initial-load. Zamiast retry martwego URL-a pobieramy
  // stronę ŚWIEŻO (bieżący IP) i podmieniamy źródło. Flaga `reResolveDone` gate'uje
  // łańcuch fallback (proxy/WebView) póki re-resolve nie skończy, i jest no-op dla
  // tubów BEZ resolvePageUrl (czyli zero wpływu na resztę).
  const didReResolveRef = React.useRef(false);
  const [reResolveDone, setReResolveDone] = React.useState(false);
  const reResolveStaleEventRef = React.useRef<typeof statusEvent | null>(null);
  // Backend-native tuby (KVS: watchporn) resolwują się na VPS i dają statyczny direct
  // CDN URL. Gdy ten URL zwietrzeje (nod CDN padł/rotował, albo token po TTL ~2h),
  // ExoPlayer pada na initial-load, a stream jest OK (faststart mp4, gra z residential
  // IP, zweryfikowane). Zamiast łatać WebView-em strony (leniwe, odrzucone), Player
  // re-resolwuje scenę PONOWNIE przez backend → świeży żywy nod + świeży token, dalej
  // natywny direct stream (0 VPS bandwidth). Dla tych tubów `gone` (404 z CDN) znaczy
  // "URL zwietrzał", NIE "scena skasowana" (backend rzuciłby HosterDead→410), więc
  // re-resolvujemy też na gone.
  //
  // galaxyporn dopisany 2026-08-14 po zgłoszeniu 7f2234eb („samo wideo działa, a apka
  // zgłasza problem z hostem"). Ekstraktor jest sprawny: telemetria z 14 dni to 1140
  // udanych odtworzeń i 25 błędów (2,1%), a resolve na żądanie oddaje działający
  // manifest w 0,4 s. Padał POJEDYNCZY nod CDN, kolejne wywołania resolve wracają
  // z RÓŻNYMI adresami (185.237.107.133, potem 203.188.166.163), więc ponowny resolve
  // po prostu ląduje na żywym węźle. Token ma ~2,8 h TTL, czyli wygasanie to nie to.
  // naughtymachinima dopisany 2026-08-18 (zgłoszenie ef728604 „od razu fallbackuje do
  // strony, z błędami 502 i 429"). Direct mp4 videos.naughtymachinima.com bez tokenu,
  // IP-bound do residential (403 z datacenter, telefon gra), telemetria 64 sukcesy / 19
  // błędów = 23% to przejściowy `Connection reset` z CDN na SPRAWNYM URL-u. Bez re-resolve
  // pojedynczy reset od razu spychał na WebView, który ładował zdławioną stronę tube'a
  // (stąd 502/429 w zgłoszeniu). Re-resolve otwiera świeże połączenie na tym samym URL-u,
  // co ratuje transient reset, a gate wstrzymuje WebView-fallback póki nie skończy.
  // 8kporner i perverzija dopisane 2026-08-27: ten sam objaw co watchporn, czyli zapisany
  // adres wietrzeje. Sprawdzone na scenach, ktore realnie padly u userow: stary adres dawal
  // 502/400, a swiezy resolve tych samych czterech scen oddal 206 z trescia. Przy perverzija
  // dochodzi manifest, ktory przestaje byc manifestem, i to teraz konczy sie 502 z proxy
  // zamiast cichego 200, wiec ponowienie ma na czym zadzialac.
  const BACKEND_RERESOLVE_ORIGINS = [
    'tube:watchporn',
    'tube:galaxyporncom',
    'tube:naughtymachinima',
    'tube:8kpornercom',
    'tube:perverzijacom',
  ];
  // Film z tuba (od 23.11.2026) ma zrodlo filmu: adres scen dalby 404.
  const resolveAgain = (id: string, playbackId: string) =>
    entityKind === 'movie'
      ? client.resolveMoviePlayback(id, playbackId)
      : client.resolvePlayback(id, playbackId);
  const canBackendReresolve =
    !!sceneId && !!params.playbackId && BACKEND_RERESOLVE_ORIGINS.includes(playOrigin ?? '');
  // Seek/decode recovery (bug f6c86847: doply/playmogo „invalid NAL length” przy
  // przewijaniu). Stream jest poprawny, faststart MP4, CDN wspiera Range 206
  // (zweryfikowane 2026-06-01 cross-IP), więc to wewnętrzny błąd seeka ExoPlayera,
  // nie HTTP. `replace(source)` otwiera świeże połączenie + re-parsuje moov; resume
  // na ostatniej dobrej pozycji ratuje playback. Twardy limit 2 prób / mount żeby
  // NIE wpaść w auto-loop. Tylko gdy player JUŻ grał (post-load, czyli seek-error,
  // nie initial-load) i błąd nie jest 404/410.
  const loadedOnceRef = React.useRef(false);
  // Ekran oddaje odtwarzanie zapasowi (proxy albo strona): wynik zglosi tamten ekran.
  const replacedRef = React.useRef(false);
  const lastGoodPositionRef = React.useRef(0);
  const seekRecoveryRef = React.useRef(0);
  // Zegar limitu startu: tylko przed pierwszym zagraniem, liczony od kazdego nowego
  // zdarzenia playera, wiec kazdy krok lancucha zapasow dostaje wlasne STALL_MS.
  React.useEffect(() => {
    if (stallEvent || loadedOnceRef.current) return;
    const st = rawStatusEvent?.status ?? player.status;
    if (st !== 'loading' && st !== 'idle') return;
    const t = setTimeout(() => {
      if (loadedOnceRef.current) return;
      setStallEvent({ status: 'error', error: { message: STALL_MESSAGE } });
    }, STALL_MS);
    return () => clearTimeout(t);
  }, [rawStatusEvent, stallEvent, player]);
  React.useEffect(() => {
    if (status === 'readyToPlay') loadedOnceRef.current = true;
  }, [status]);

  // Re-resolve IP-bound tubów (sxyprn/eporner/fpoxxx) na initial-load error: pobierz
  // stronę ŚWIEŻO z urządzenia (token bound do bieżącego IP) i podmień źródło. Tylko
  // 1× / mount. No-op gdy brak resolvePageUrl. Po zakończeniu (sukces lub nie)
  // ustawia reResolveDone → odblokowuje łańcuch fallback gdy nie pomogło.
  React.useEffect(() => {
    if (status !== 'error' || loadedOnceRef.current) return;
    if (didReResolveRef.current || !playOrigin) return;
    const phoneSide = !!resolvePageUrl;
    if (!phoneSide && !canBackendReresolve) return; // brak drogi re-resolve → łańcuch fallback
    // Phone-side (sxyprn/eporner/fpoxxx): gone = skasowany post → nie re-resolve, łańcuch
    // oznaczy dead. Backend-native (watchporn): gone = zwietrzały URL → re-resolve TAK.
    if (phoneSide && isGoneError(playerError?.message)) return;
    didReResolveRef.current = true;
    let cancelled = false;
    // Zdarzenie bledu, na ktorym ruszylismy. Po podmianie zrodla status zostaje 'error', az
    // player zglosi nowe zdarzenie, wiec reResolveDone ustawia dopiero efekt nizej.
    const errorEvent = statusEvent;
    (async () => {
      let swapped = false;
      try {
        let links: StreamLink[] = [];
        const phoneResolver = resolvePageUrl ? PHONE_RESOLVERS[playOrigin] : undefined;
        if (resolvePageUrl && phoneResolver) {
          links = await phoneResolver(resolvePageUrl);
        } else if (canBackendReresolve && sceneId && params.playbackId) {
          // Świeży resolve przez backend (VPS re-runuje extractor KVS → nowy nod + token).
          const res = await resolveAgain(sceneId, params.playbackId);
          links = (res.links || []).filter((l) => !!l.direct_url || !!l.stream_url);
        }
        const fresh = links.find((l) => !!l.direct_url) || links[0];
        const freshUrl = fresh?.direct_url || fresh?.stream_url;
        if (!cancelled && freshUrl && freshUrl !== url) {
          replaceSource({
            source: fresh?.headers ? { uri: freshUrl, headers: fresh.headers } : freshUrl,
            uri: freshUrl,
            headers: fresh?.headers ?? undefined,
            proxyUrl: fresh?.stream_url ?? undefined,
          });
          player.play();
          viaRef.current = `${viaRef.current.replace(/-re$/, '')}-re`;
          swapped = true;
          return; // sukces → status zmieni się z 'error', łańcuch fallback nie ruszy
        }
        // Phone-resolve zadziałał, ale dał TEN SAM URL, czyli strona parsuje się dobrze,
        // a pada samo pobranie z CDN. Typowo: DNS/ISP usera blokuje hosta CDN (audit
        // 2026-07-26: sieć zgłaszającego nulluje `vid-*.eporner.com` → 0.0.0.0, podczas gdy
        // `www.eporner.com` działa). Wtedy łańcuch fallback NIE ratuje: dla phone-resolved
        // linków `fallbackProxyUrl === url` (resolver ustawia stream_url = direct_url), więc
        // krok proxy jest no-opem i lecimy prosto do WebView = strona hostera z reklamami
        // ("załadowała się reklama zamiast wideo"). Bierzemy więc PRAWDZIWE proxy z backendu
        // (VPS pobiera swoim DNS-em i streamuje do nas). Tylko na ścieżce błędu.
        if (!cancelled && !!resolvePageUrl && sceneId && params.playbackId) {
          const res = await resolveAgain(sceneId, params.playbackId);
          const viaProxy = (res.links || [])
            .map((l) => l.stream_url)
            .find((u): u is string => !!u && u !== url);
          if (!cancelled && viaProxy) {
            replaceSource({ source: viaProxy, uri: viaProxy });
            viaRef.current = 'proxy-re';
            player.play();
            swapped = true;
            return;
          }
        }
      } catch {
        // ignore → łańcuch fallback przejmie (proxy/embed/error)
      } finally {
        if (cancelled) {
          // nic: ekran albo zrodlo juz inne
        } else if (swapped) {
          reResolveStaleEventRef.current = errorEvent;
        } else {
          setReResolveDone(true);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // statusEvent celowo poza zaleznosciami: efekt rusza raz, na zdarzeniu bledu (status, playerError).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, resolvePageUrl, canBackendReresolve, playOrigin, playerError, player, url, client, sceneId, params.playbackId, replaceSource]);

  // Re-resolve podmienil zrodlo: status trzyma jeszcze stary blad, az player zglosi nowe
  // zdarzenie. Na starym bledzie lancuch zapasow i telemetria ruszaly, choc nowy adres
  // dopiero sie ladowal (przeglad kodu 2.11.2026). Porownujemy obiekt zdarzenia, nie
  // status, bo 'loading' i nowy 'error' moga wpasc w jeden render.
  React.useEffect(() => {
    if (reResolveStaleEventRef.current && statusEvent !== reResolveStaleEventRef.current) {
      reResolveStaleEventRef.current = null;
      setReResolveDone(true);
    }
  }, [statusEvent]);

  // Re-resolve jest STOSOWALNY tylko na initial-load. Musi ODZWIERCIEDLAĆ dokładnie
  // warunki efektu wyżej, inaczej gate łańcucha fallback (i spinner recoveryPending)
  // czeka na re-resolve który nigdy nie ruszy → deadlock: wieczny „Reconnecting", zero
  // „Mark broken" (review 0/1/3). Phone-side (IP-bound): pomijamy gone (skasowany post).
  // Backend-native (watchporn): re-resolvujemy też na gone (zwietrzały URL, nie kasacja).
  const reResolveApplicable =
    !loadedOnceRef.current &&
    ((!!resolvePageUrl && !isGoneError(playerError?.message)) || canBackendReresolve);

  React.useEffect(() => {
    if (status !== 'error') return;
    // Step 0: post-load decode/seek error → recover in-place (przed proxy/WebView,
    // które są dla INITIAL-load errorów IP-bound CDN).
    if (
      loadedOnceRef.current &&
      seekRecoveryRef.current < 2 &&
      !isGoneError(playerError?.message)
    ) {
      seekRecoveryRef.current += 1;
      const resumeAt = lastGoodPositionRef.current;
      try {
        // To, co gralo, a nie pierwotny adres z trasy (ten po re-resolve bywa martwy).
        player.replace(playingRef.current.source);
        setTimeout(() => {
          try {
            if (resumeAt > 0) player.currentTime = resumeAt;
            player.play();
          } catch {
            // disposed/za wcześnie, następny error tick spróbuje znów (do limitu)
          }
        }, 700);
        return; // replace zaplanowany → czekamy na reload
      } catch {
        // replace padł (player disposed) → wyczerp seek-recovery i PRZEPUŚĆ do łańcucha
        // fallback niżej (wcześniej `return` blokował to mimo komentarza → stuck spinner).
        seekRecoveryRef.current = 2;
      }
    }
    // Gate: dla IP-bound tubów czekaj na re-resolve TYLKO gdy jest stosowalny (initial-load,
    // nie-gone). Gone/post-load → re-resolve nie ruszy, więc nie blokuj łańcucha (deadlock).
    if (reResolveApplicable && !reResolveDone) return;
    // Step 1 → 2: direct fail (403/410/etc), spróbuj proxy URL.
    if (fallbackProxyUrl && !didFallbackProxyRef.current && url !== fallbackProxyUrl) {
      didFallbackProxyRef.current = true;
      replacedRef.current = true;
      nav.replace('Player', {
        url: fallbackProxyUrl,
        sceneId,
        origin: playOrigin,
        playbackId: params.playbackId,
        entityKind,
        durationSec,
        refererHost,
        title,
        // Proxy URL nie wymaga headers (proxy sam dodaje Referer przy upstream fetch).
        headers: undefined,
        fallbackProxyUrl: undefined,  // już użyty
        fallbackEmbedUrl,  // zostawiamy do step 3
        noExtract: params.noExtract,
        via: 'proxy',
        altEmbedUrls: params.altEmbedUrls,
      });
      return;
    }
    // Step 2 → 3: proxy też failed, spróbuj WebView z embed URL.
    if (fallbackEmbedUrl && !didFallbackWebViewRef.current) {
      didFallbackWebViewRef.current = true;
      // porndoe: link podpisany pod adres nie gra w ExoPlayerze na czesci sieci, wiec
      // zapasem jest granie w stronie (lib/pageMode.ts), nie wyciaganie adresu z WebView.
      const inPage = PAGE_MODE_ORIGINS.includes(playOrigin ?? '');
      replacedRef.current = true;
      nav.replace('Player', {
        url: fallbackEmbedUrl,
        sceneId,
        origin: playOrigin,
        playbackId: params.playbackId,
        entityKind,
        durationSec,
        refererHost,
        title,
        mode: 'webview',
        // Droga, ktora wlasnie padla; WebView dopisze do niej '>wv', gdy wyciagnie adres.
        via: viaRef.current,
        inPage,
        // Adres wyciagniety z tej strony juz padl: drugi raz WebView tylko gra, bez petli.
        noExtract: params.noExtract,
        // Gdy i strona tego hostera nie da filmu, WebView przejdzie na nastepny.
        altEmbedUrls: params.altEmbedUrls,
      });
    }
  }, [status, fallbackProxyUrl, fallbackEmbedUrl, url, nav, sceneId, durationSec, refererHost, title, player, playerError, resolvePageUrl, reResolveApplicable, reResolveDone, playOrigin, params.noExtract, params.altEmbedUrls]);

  // Telemetria odtwarzania (ranking źródeł). Tylko native-player path (WebView mode
  // ma osobny komponent, nie umiemy tam wykryć sukcesu → pomijamy, fair). Jeden ping
  // per mount. SUCCESS = pierwszy readyToPlay (z ttff). ERROR = terminal native error
  // bez pozostałych fallbacków i bez wcześniejszego zagrania (nie penalizujemy źródeł
  // które jeszcze się ratują proxy/WebView).
  const playTelemetryMountRef = React.useRef<number | null>(null);
  if (playTelemetryMountRef.current === null) playTelemetryMountRef.current = Date.now();
  const playTelemetrySentRef = React.useRef(false);
  React.useEffect(() => {
    if (playTelemetrySentRef.current || !playOrigin) return;
    if (status === 'readyToPlay') {
      playTelemetrySentRef.current = true;
      // Zagralo dopiero proxy po ponownym rozwiazaniu: na tym telefonie bezposredni link nie
      // gra, nastepne odtworzenia od razu przez proxy (lib/proxyMode.ts, sxyprn).
      if (viaRef.current === 'proxy-re') rememberProxyMode(playOrigin).catch(() => {});
      client.reportPlaybackEvent({
        origin: playOrigin,
        status: 'success',
        scene_id: sceneId,
        ttff_ms: Date.now() - (playTelemetryMountRef.current ?? Date.now()),
        via: viaRef.current,
        ...finishAttempt(sceneId, playOrigin),
      });
    }
  }, [status, playOrigin, client, sceneId]);
  React.useEffect(() => {
    if (playTelemetrySentRef.current || !playOrigin) return;
    if (status !== 'error' || loadedOnceRef.current) return;
    // Re-resolve jeszcze trwa albo podmienione zrodlo sie laduje: blad teraz zamknalby
    // telemetrie tego ekranu i sukces po ratunku juz by nie poszedl (przeglad kodu 2.11.2026).
    if (reResolveApplicable && !reResolveDone) return;
    // Efekt lancucha wyzej (ten sam przebieg) wlasnie oddal odtwarzanie proxy albo WebView.
    // Ten ekran nie zglasza bledu, bo zrodlo moze sie jeszcze uratowac.
    if (didFallbackProxyRef.current || didFallbackWebViewRef.current) return;
    const proxyPending = !!fallbackProxyUrl && !didFallbackProxyRef.current && url !== fallbackProxyUrl;
    const webviewPending = !!fallbackEmbedUrl && !didFallbackWebViewRef.current;
    if (proxyPending || webviewPending) return; // jeszcze jest fallback do spróbowania
    playTelemetrySentRef.current = true;
    client.reportPlaybackEvent({
      origin: playOrigin,
      status: 'error',
      scene_id: sceneId,
      error_kind:
        playerError?.message === STALL_MESSAGE ? 'stall' : errorGone ? 'gone' : errorBlocked ? 'blocked' : 'player_error',
      error_detail: playerError?.message ? String(playerError.message).slice(0, 512) : undefined,
      via: viaRef.current,
      ...finishAttempt(sceneId, playOrigin),
    });
  }, [status, playOrigin, fallbackProxyUrl, fallbackEmbedUrl, url, playerError, client, sceneId, reResolveApplicable, reResolveDone]);

  const lastReportedRef = React.useRef(0);
  // Lokalny tick co 500ms, driver dla custom scrubber + time labels. expo-video
  // ma `timeUpdate` event ale firuje z mniejszą częstotliwością niż chcemy dla UI.
  const [position, setPosition] = React.useState(0);
  // Do ktorej sekundy wideo jest juz pobrane (jasniejszy pasek na scrubberze), skok
  // w tym zakresie nie czeka na siec.
  const [buffered, setBuffered] = React.useState(0);
  const [knownDuration, setKnownDuration] = React.useState<number>(durationSec ?? 0);
  // Ostatnia pozycja i dlugosc z ticku. Zapis przy wyjsciu bral je z playera, ale cleanup
  // useVideoPlayer (zadeklarowany wyzej) zwalnia go pierwszy, wiec ostatnie sekundy
  // przepadaly w pustym catch (przeglad kodu 2.11.2026).
  const tickPosRef = React.useRef(0);
  const tickDurRef = React.useRef(0);
  React.useEffect(() => {
    const tick = setInterval(() => {
      try {
        const pos = player.currentTime || 0;
        tickPosRef.current = pos;
        tickDurRef.current = player.duration || 0;
        setPosition(pos);
        setBuffered(Math.max(pos, player.bufferedPosition || 0));
        // Ostatnia „dobra” pozycja dla seek-recovery (tylko gdy faktycznie gra).
        if (player.playing && pos > 0) lastGoodPositionRef.current = pos;
        const dur = player.duration || 0;
        if (dur > 0 && Math.abs(dur - knownDuration) > 0.5) setKnownDuration(dur);
        const posInt = Math.floor(pos);
        const durInt = Math.floor(dur || durationSec || 0) || null;
        if (posInt > 0 && Math.abs(posInt - lastReportedRef.current) >= 10) {
          lastReportedRef.current = posInt;
          upsertProgress({
              position_sec: posInt,
              duration_sec: durInt ?? undefined,
              // "Watched" = email-style "read": min. 30s aktywnej odtwarzania (bo 1 sec
              // to przypadkowy klik). Tile z `finished=true` jest dim'owany w listach
              // jako sygnał "to widziałem już". Nie chcemy threshold 95%, to nie Netflix,
              // user przegląda materiał, decyduje po pierwszych sekundach.
              finished: posInt >= 30,
            })
            .catch(() => {});
        }
      } catch {
        // disposed
      }
    }, 500);
    return () => {
      clearInterval(tick);
      try {
        const pos = Math.floor(tickPosRef.current);
        const dur = Math.floor(tickDurRef.current || durationSec || 0) || null;
        if (pos > 0) {
          upsertProgress({
              position_sec: pos,
              duration_sec: dur ?? undefined,
              finished: pos >= 30,
            })
            .catch(() => {});
        }
      } catch {
        // best-effort
      }
    };
  }, [player, sceneId, durationSec, upsertProgress, knownDuration]);

  // ----- controls visibility (auto-hide po 3.5s bez interakcji) ----------------
  const [controlsVisible, setControlsVisible] = React.useState(true);
  const fade = React.useRef(new Animated.Value(1)).current;
  const hideTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancelHide = React.useCallback(() => {
    if (hideTimerRef.current) {
      clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);
  const scheduleHide = React.useCallback(() => {
    cancelHide();
    hideTimerRef.current = setTimeout(() => setControlsVisible(false), 3500);
  }, [cancelHide]);
  React.useEffect(() => {
    Animated.timing(fade, {
      toValue: controlsVisible ? 1 : 0,
      duration: 180,
      useNativeDriver: true,
    }).start();
    if (controlsVisible) scheduleHide();
    else cancelHide();
  }, [controlsVisible, fade, scheduleHide, cancelHide]);
  React.useEffect(() => () => cancelHide(), [cancelHide]);
  // Kazde wcisniecie przycisku liczy chowanie od nowa. Samo setControlsVisible(true) przy
  // juz widocznym sterowaniu nie ruszalo licznika, wiec pasek znikal w trakcie klikania
  // (np. trzecie stukniecie w "Fit" trafialo juz w puste wideo).
  pokeControlsRef.current = () => {
    setControlsVisible(true);
    scheduleHide();
  };

  // ----- gesture overlay state (popups for ±10s i 2x) -------------------------
  const [seekHint, setSeekHint] = React.useState<'left' | 'right' | null>(null);
  const [seekDelta, setSeekDelta] = React.useState(0);
  const seekHintTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const showSeekHint = React.useCallback((side: 'left' | 'right', delta: number) => {
    setSeekHint(side);
    setSeekDelta((d) => (Math.sign(d) === Math.sign(delta) ? d + delta : delta));
    if (seekHintTimerRef.current) clearTimeout(seekHintTimerRef.current);
    seekHintTimerRef.current = setTimeout(() => {
      setSeekHint(null);
      setSeekDelta(0);
    }, 700);
  }, []);
  React.useEffect(() => () => {
    if (seekHintTimerRef.current) clearTimeout(seekHintTimerRef.current);
  }, []);

  const [speedActive, setSpeedActive] = React.useState(false);

  // ----- pan-to-seek (horizontal swipe scrub) ---------------------------------
  // Activation: 20px threshold po X, więc nie konfliktuje z double-tap (dużo krótszy
  // ruch) ani long-press (statyczny). Mapping: pełna szerokość ekranu = całe wideo,
  // jak YouTube / IG stories. Seek na koniec gestu (nie podczas onUpdate) bo
  // expo-video nie radzi sobie z 60Hz seekingiem, buffer hits + flicker.
  const panStartTimeRef = React.useRef(0);
  const [panSeekTarget, setPanSeekTarget] = React.useState<number | null>(null);

  // Layout overlaya: szerokosc mowi double-tapowi i glosnosci, ktora to polowa, wysokosc
  // skaluje przesuniecie glosnosci.
  const layoutWidthRef = React.useRef(0);
  const layoutHeightRef = React.useRef(0);
  const onLayout = React.useCallback((e: LayoutChangeEvent) => {
    layoutWidthRef.current = e.nativeEvent.layout.width;
    layoutHeightRef.current = e.nativeEvent.layout.height;
  }, []);

  // ----- gesture definitions --------------------------------------------------
  // Single-tap → toggle controls. Czeka aż double-tap fail (~250ms by RNGH default).
  // Bez tego pierwszy tap z double-tap-a togglowałby controls.
  const singleTap = React.useMemo(
    () =>
      Gesture.Tap()
        .numberOfTaps(1)
        .maxDuration(250)
        .onEnd((_e, success) => {
          if (!success) return;
          setControlsVisible((v) => !v);
        })
        .runOnJS(true),
    [],
  );

  const doubleTap = React.useMemo(
    () =>
      Gesture.Tap()
        .numberOfTaps(2)
        .maxDelay(280)
        .onEnd((e, success) => {
          if (!success) return;
          const w = layoutWidthRef.current;
          const isRight = w > 0 && e.x > w / 2;
          // Krok z ustawien (Settings → Playback), domyslnie 15 s: bug-report 2026-05-16
          // (#cdff6341), 10 s bylo za krotkie na pomijanie intro.
          const step = doubleTapSecRef.current;
          const delta = isRight ? step : -step;
          try {
            player.seekBy(delta);
          } catch {
            // ignore
          }
          showSeekHint(isRight ? 'right' : 'left', delta);
          Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => {});
          // NIE pokazujemy pełnych kontrolek przy double-tap seeku, seek ma własny
          // popup ±15s (showSeekHint). Wcześniej setControlsVisible(true) wyrzucał
          // duży przycisk pauzy na środek na 3.5s (bug-report dc4e91fb).
        })
        .runOnJS(true),
    [player, showSeekHint],
  );

  // Stan wyciszenia SPRZED 2× (żeby przywrócić dokładnie preferencję usera po puszczeniu).
  const preSpeedMutedRef = React.useRef(true);
  // Czy 2× REALNIE wystartowało. `onFinalize` odpala się też dla FAILED/CANCELLED
  // (zwykły tap albo scroll, który przejmie palec), bez tej flagi restore mute'a
  // leciał z NIEaktualnym refem i wyciszał dźwięk przy zwykłym dotknięciu ekranu
  // (regresja, report fad4b317 „Audio cuts out on screen interactions").
  const speedStartedRef = React.useRef(false);
  // Long-press → 2× speed dopóki trzymasz. minDuration 220ms żeby nie konfliktowało
  // z double-tap (drugi tap trwa krócej). onTouchesUp finalizuje gest.
  const longPress = React.useMemo(
    () =>
      Gesture.LongPress()
        .minDuration(220)
        .maxDistance(30)
        .onStart(() => {
          speedStartedRef.current = true;
          try {
            // Wycisz na czas 2×, przyspieszony dźwięk (chipmunk) jest nieprzyjemny
            // (report 35bbf428). Zapamiętujemy stan usera i przywracamy po puszczeniu.
            preSpeedMutedRef.current = player.muted;
            player.muted = true;
            player.playbackRate = 2.0;
          } catch {
            // ignore
          }
          setSpeedActive(true);
          Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
        })
        // onEnd palpi gdy gesture state → END (palec puszczony NORMALNIE).
        // onFinalize to safety-net dla CANCELLED/FAILED, np. gdy systemowy
        // gesture (scroll, swipe back) przejmie palec. Bez tego playbackRate
        // zostawał na 2.0 i user musiał drugi raz tapnąć żeby wyłączyć
        // (zgłoszone 2026-05-10, bug-report #f53e50b9). Wcześniejszy kod
        // używał nieudokumentowanego `.onTouchesUp/Cancelled` które na LongPress
        // gesture nie wywoływały się w wszystkich scenariuszach.
        .onEnd(() => {
          try {
            player.playbackRate = 1.0;
            // Restore TYLKO gdy 2× realnie wystartowało (patrz speedStartedRef).
            if (speedStartedRef.current) {
              player.muted = preSpeedMutedRef.current;
              speedStartedRef.current = false;
            }
          } catch {
            // ignore
          }
          setSpeedActive(false);
        })
        .onFinalize(() => {
          try {
            if (player.playbackRate !== 1.0) {
              player.playbackRate = 1.0;
            }
            // FAILED/CANCELLED bez onStart (tap, scroll) → NIE dotykaj mute'a.
            if (speedStartedRef.current) {
              player.muted = preSpeedMutedRef.current;
              speedStartedRef.current = false;
            }
          } catch {
            // ignore
          }
          setSpeedActive(false);
        })
        .runOnJS(true),
    [player],
  );

  const dur = knownDuration || durationSec || 0;
  // Gest scrubbera powstaje raz (useMemo), więc czyta długość przez ref, nie z domknięcia.
  const durRef = React.useRef(dur);
  React.useEffect(() => {
    durRef.current = dur;
  }, [dur]);

  const panSeek = React.useMemo(
    () =>
      Gesture.Pan()
        // Aktywacja dopiero po 20px w bok, niżej myliłoby się z drgnięciem palca
        // przy tap. Pionowy ruch >40px abortuje (rezerwa na future zoom/brightness).
        .activeOffsetX([-20, 20])
        .failOffsetY([-40, 40])
        .onStart(() => {
          cancelHide();
          panStartTimeRef.current = player.currentTime || 0;
          // NIE pokazujemy pełnych kontrolek przy swipe-seeku, pan ma własny popup
          // ±czas (panSeekBubble). Wcześniej setControlsVisible(true) wyrzucał duży
          // przycisk pauzy na środek i zostawiał go ~3.5s po puszczeniu (report dccc05e4).
          Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
        })
        .onUpdate((e) => {
          const w = layoutWidthRef.current;
          if (w <= 0 || dur <= 0) return;
          const deltaSec = (e.translationX / w) * dur;
          const target = Math.max(0, Math.min(dur, panStartTimeRef.current + deltaSec));
          setPanSeekTarget(target);
        })
        .onEnd((e) => {
          const w = layoutWidthRef.current;
          if (w > 0 && dur > 0) {
            const deltaSec = (e.translationX / w) * dur;
            const target = Math.max(0, Math.min(dur, panStartTimeRef.current + deltaSec));
            try {
              player.currentTime = target;
            } catch {
              // ignore
            }
          }
          setPanSeekTarget(null);
          scheduleHide();
        })
        .onFinalize((_e, success) => {
          if (!success) setPanSeekTarget(null);
        })
        .runOnJS(true),
    [player, dur, cancelHide, scheduleHide],
  );

  // ----- glosnosc przesunieciem w pionie po prawej stronie ---------------------
  // Jak w MyPGallery i MX Playerze. Glosnosc playera (0..1), nie systemowa: systemowa
  // wymaga modulu natywnego, czyli nowego APK. Lewa polowa zostaje na jasnosc (etap 2),
  // na razie pionowy ruch tam nic nie robi, tak jak dotad.
  const [volumeHud, setVolumeHud] = React.useState<number | null>(null);
  const volStartRef = React.useRef(1);
  const volSideRef = React.useRef(false);
  const volHudTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  React.useEffect(() => () => {
    if (volHudTimerRef.current) clearTimeout(volHudTimerRef.current);
  }, []);
  const volumePan = React.useMemo(
    () =>
      Gesture.Pan()
        // Pion od 15 px; poziomy ruch 25 px oddaje gest przewijaniu (panSeek rusza od 20).
        .activeOffsetY([-15, 15])
        .failOffsetX([-25, 25])
        .onStart((e) => {
          const w = layoutWidthRef.current;
          volSideRef.current = w > 0 && e.x > w / 2;
          if (!volSideRef.current) return;
          if (volHudTimerRef.current) clearTimeout(volHudTimerRef.current);
          let v = 1;
          try {
            v = player.muted ? 0 : player.volume;
          } catch {
            // ignore
          }
          volStartRef.current = v;
          setVolumeHud(v);
        })
        .onUpdate((e) => {
          if (!volSideRef.current) return;
          // 60% wysokosci ekranu = cala skala, w poziomie wystarczy krotki ruch kciuka.
          const h = layoutHeightRef.current || 1;
          const v = Math.max(0, Math.min(1, volStartRef.current - e.translationY / (h * 0.6)));
          const silent = v < 0.01;
          try {
            player.volume = v;
            player.muted = silent;
          } catch {
            // ignore
          }
          setMuted(silent);
          setVolumeHud(v);
        })
        .onFinalize(() => {
          if (!volSideRef.current) return;
          volSideRef.current = false;
          if (volHudTimerRef.current) clearTimeout(volHudTimerRef.current);
          volHudTimerRef.current = setTimeout(() => setVolumeHud(null), 700);
        })
        .runOnJS(true),
    [player],
  );

  // panSeek + longPress mają niezależne triggery (motion 20px vs hold 220ms),
  // więc nie powinny się blokować, Gesture.Race pozwala pierwszemu który ACTIVATE
  // wygrać natychmiast. Wcześniejszy Exclusive(panSeek, ...) wymagał żeby panSeek
  // FAIL zanim longPress wystartuje, ale Pan z activeOffsetX nie failuje dopóki
  // touch trwa, efekt: longPress odpalał się dopiero przy puszczeniu palca
  // (bug-report 68483c6d 2026-05-23 v0.1.9: "Jak przytrzymuje nic. Dopiero jak
  // się puści, X2 pojawia się i znika"). Naprawa z 0136b68 (reorder Exclusive)
  // adresowała tylko interakcję z doubleTap, nie z panSeek.
  // Tap pair pozostaje Exclusive, singleTap MUSI czekać aż doubleTap fail,
  // inaczej każdy double-tap byłby najpierw zinterpretowany jako single (toggle controls).
  const composedGesture = React.useMemo(
    () => Gesture.Race(panSeek, volumePan, longPress, Gesture.Exclusive(doubleTap, singleTap)),
    [panSeek, volumePan, longPress, doubleTap, singleTap],
  );

  // ----- blokada ekranu ----------------------------------------------------------
  // Klodka chowa sterowanie i wylacza gesty (telefon w kieszeni, ogladanie na lezaco).
  // Tapniecie pokazuje na chwile przycisk odblokowania.
  const [locked, setLocked] = React.useState(false);
  const [unlockHint, setUnlockHint] = React.useState(false);
  const unlockTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  React.useEffect(() => () => {
    if (unlockTimerRef.current) clearTimeout(unlockTimerRef.current);
  }, []);
  const lockTap = React.useMemo(
    () =>
      Gesture.Tap()
        .onEnd((_e, success) => {
          if (!success) return;
          setUnlockHint(true);
          if (unlockTimerRef.current) clearTimeout(unlockTimerRef.current);
          unlockTimerRef.current = setTimeout(() => setUnlockHint(false), 2500);
        })
        .runOnJS(true),
    [],
  );
  const lockScreen = React.useCallback(() => {
    setLocked(true);
    setControlsVisible(false);
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
  }, []);
  const unlockScreen = React.useCallback(() => {
    setLocked(false);
    setUnlockHint(false);
    setControlsVisible(true);
  }, []);

  // ----- dopasowanie obrazu (caly / przyciety / rozciagniety) --------------------
  const [fitHint, setFitHint] = React.useState<string | null>(null);
  const fitHintTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  React.useEffect(() => () => {
    if (fitHintTimerRef.current) clearTimeout(fitHintTimerRef.current);
  }, []);
  const cycleFit = React.useCallback(() => {
    const next = FIT_ORDER[(FIT_ORDER.indexOf(videoFit) + 1) % FIT_ORDER.length];
    setVideoFit(next);
    setFitHint(FIT_LABEL[next]);
    if (fitHintTimerRef.current) clearTimeout(fitHintTimerRef.current);
    fitHintTimerRef.current = setTimeout(() => setFitHint(null), 900);
    pokeControlsRef.current();
  }, [videoFit, setVideoFit]);

  // ----- scrubber pan ---------------------------------------------------------
  const [scrubX, setScrubX] = React.useState<number | null>(null);
  const scrubBarWidthRef = React.useRef(0);
  const scrubBarLayout = React.useCallback((e: LayoutChangeEvent) => {
    scrubBarWidthRef.current = e.nativeEvent.layout.width;
  }, []);
  const scrubGesture = React.useMemo(
    () =>
      Gesture.Pan()
        .onStart((e) => {
          cancelHide();
          setScrubX(Math.max(0, Math.min(scrubBarWidthRef.current, e.x)));
        })
        .onUpdate((e) => {
          setScrubX(Math.max(0, Math.min(scrubBarWidthRef.current, e.x)));
        })
        .onEnd((e) => {
          const w = scrubBarWidthRef.current;
          // `durRef`, NIE `knownDuration`: pasek RYSUJE się z `dur`, czyli z fallbackiem
          // na długość z metadanych sceny, gdy player jeszcze nie zgłosił swojej. Warunek
          // na samym `knownDuration` powodował, że przy takim źródle uchwyt i czas jechały
          // za palcem, a po puszczeniu nie działo się nic. Ref, bo gest jest zbudowany raz
          // i domykałby starą wartość.
          const total = durRef.current;
          if (w > 0 && total > 0) {
            const ratio = Math.max(0, Math.min(1, e.x / w));
            try {
              player.currentTime = ratio * total;
            } catch {
              // ignore
            }
          }
          setScrubX(null);
          scheduleHide();
        })
        .runOnJS(true),
    [player, cancelHide, scheduleHide],
  );

  // ----- fullscreen toggle ----------------------------------------------------
  const [isLandscape, setIsLandscape] = React.useState(false);
  const toggleFullscreen = React.useCallback(async () => {
    if (isLandscape) {
      if (isFreeRotation()) await ScreenOrientation.unlockAsync().catch(() => {});
      else {
        await ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(
          () => {},
        );
      }
      setIsLandscape(false);
    } else {
      await ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.LANDSCAPE).catch(
        () => {},
      );
      setIsLandscape(true);
    }
    pokeControlsRef.current();
  }, [isLandscape]);

  // ----- helpers --------------------------------------------------------------
  const togglePlay = React.useCallback(() => {
    if (player.playing) player.pause();
    else {
      // Na koncu filmu play zaczyna od poczatku, zamiast stac na ostatniej klatce.
      try {
        if (player.duration > 0 && player.currentTime >= player.duration - 0.5) player.currentTime = 0;
      } catch {
        // ignore
      }
      player.play();
    }
    pokeControlsRef.current();
  }, [player]);

  // ----- nastepny film -----------------------------------------------------------
  // Po koncu sceny karta "Up next" z podobnych scen (pierwsza nieobejrzana), a przy
  // wlaczonym autoodtwarzaniu odliczanie. Start przez ekran sceny z `autoplay`, czyli
  // ta sama sciezka co szybkie odtwarzanie z kafelka (wybor zrodla, jakosc, resolve).
  // Filmy (movie) nie maja listy podobnych, wiec tam tego nie ma.
  const isScene = !!sceneId && entityKind !== 'movie';
  const [upNext, setUpNext] = React.useState<SceneOut | null>(null);
  const [countdown, setCountdown] = React.useState<number | null>(null);
  // Jedna lista podobnych na ekran: Next, karta Up next i arkusz "Similar".
  const similarRef = React.useRef<Promise<SceneOut[]> | null>(null);
  const loadSimilar = React.useCallback((): Promise<SceneOut[]> => {
    if (!isScene) return Promise.resolve([]);
    if (!similarRef.current) {
      similarRef.current = client
        .getSimilarScenes(sceneId, 12)
        .then((r) => (r.items ?? []).filter((s) => s.id !== sceneId && s.playback_sources.length > 0))
        .catch(() => {
          similarRef.current = null;
          return [];
        });
    }
    return similarRef.current;
  }, [client, sceneId, isScene]);
  const findNext = React.useCallback(
    (): Promise<SceneOut | null> => loadSimilar().then((items) => items.find((s) => !s.finished) ?? items[0] ?? null),
    [loadSimilar],
  );
  const playNext = React.useCallback(
    (scene: SceneOut) => {
      setCountdown(null);
      nav.replace('SceneDetail', { id: scene.id, autoplay: true, bestQuality: true });
    },
    [nav],
  );
  const goNext = React.useCallback(async () => {
    const scene = upNext ?? (await findNext());
    if (scene) playNext(scene);
  }, [upNext, findNext, playNext]);
  useEventListener(player, 'playToEnd', () => {
    if (!isScene) return;
    setControlsVisible(true);
    findNext().then((scene) => {
      if (!scene) return;
      setUpNext(scene);
      if (autoplayNext) setCountdown(UP_NEXT_COUNTDOWN_SEC);
    });
  });
  React.useEffect(() => {
    if (countdown === null) return;
    if (countdown <= 0) {
      if (upNext) playNext(upNext);
      return;
    }
    const t = setTimeout(() => setCountdown((c) => (c === null ? null : c - 1)), 1000);
    return () => clearTimeout(t);
  }, [countdown, upNext, playNext]);
  // Arkusz "Similar" nad wideo (2026-11-02, wzor z MyPGallery "Recommended for you"):
  // podobne sceny bez wychodzenia z odtwarzacza, wideo gra dalej pod spodem. Warstwa w tym
  // ekranie, nie Modal: okna Modal nie maja FLAG_SECURE.
  const [similarOpen, setSimilarOpen] = React.useState(false);
  const [similar, setSimilar] = React.useState<SceneOut[] | null>(null);
  const openSimilar = React.useCallback(() => {
    setSimilarOpen(true);
    loadSimilar().then(setSimilar);
  }, [loadSimilar]);
  React.useEffect(() => {
    if (!similarOpen) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      setSimilarOpen(false);
      return true;
    });
    return () => sub.remove();
  }, [similarOpen]);
  // Powrot do ogladania (przewiniecie wstecz, play) chowa karte.
  React.useEffect(() => {
    if (isPlaying) {
      setUpNext(null);
      setCountdown(null);
    }
  }, [isPlaying]);

  const progressRatio = dur > 0 ? Math.min(1, Math.max(0, position / dur)) : 0;
  const bufferedRatio = dur > 0 ? Math.min(1, Math.max(0, buffered / dur)) : 0;
  const scrubbingRatio =
    scrubX !== null && scrubBarWidthRef.current > 0
      ? Math.max(0, Math.min(1, scrubX / scrubBarWidthRef.current))
      : null;
  // Priorytet: scrubber (palec na pasku) > pan-seek (swipe na video) > playback.
  const panSeekRatio = panSeekTarget !== null && dur > 0 ? panSeekTarget / dur : null;
  const displayRatio = scrubbingRatio ?? panSeekRatio ?? progressRatio;
  // Aktywne przewijanie (palec na pasku albo swipe), chowamy wtedy duży środkowy
  // przycisk play/pauza (report dccc05e4): przy seeku nie chcesz wielkiej pauzy na ekranie.
  const isSeeking = panSeekTarget !== null || scrubX !== null;
  const displayedTime =
    scrubbingRatio !== null
      ? scrubbingRatio * dur
      : panSeekTarget !== null
        ? panSeekTarget
        : position;

  // Czy jest jeszcze JAKAKOLWIEK ścieżka ratunku w toku? Gdy tak, NIE pokazuj
  // terminalnego błędu z „Mark broken", bo za chwilę zagra (report dafa8cdb: eporner/
  // sxyprn/fpoxxx native pada na starcie, re-resolve podmienia URL ~1-3s później i gra;
  // przez tę chwilę migało „Playback failed / Mark broken"). Lustro logiki telemetrii:
  // re-resolve IP-bound, in-place seek-recovery, proxy albo WebView jeszcze nie próbowane.
  const recoveryPending =
    status === 'error' &&
    ((reResolveApplicable && !reResolveDone) ||
      (loadedOnceRef.current && seekRecoveryRef.current < 2 && !isGoneError(playerError?.message)) ||
      (!!fallbackProxyUrl && !didFallbackProxyRef.current && url !== fallbackProxyUrl) ||
      (!!fallbackEmbedUrl && !didFallbackWebViewRef.current));

  // Wyjscie przed pierwsza klatka bez zadnego zdarzenia (22.11.2026): kolko ladowania,
  // "Reconnecting…" albo ekran bledu, ktory nie zdazyl sie zglosic. Wczesniej nie zostawal
  // zaden slad, wiec zawieszone zrodla wygladaly w danych na zdrowe. 'abandoned' nie wchodzi
  // do rankingu linkow, raport pokazuje je osobno.
  const exitStageRef = React.useRef<'loading' | 'recovery' | 'error_screen'>('loading');
  exitStageRef.current = recoveryPending ? 'recovery' : status === 'error' ? 'error_screen' : 'loading';
  React.useEffect(
    () => () => {
      if (playTelemetrySentRef.current || replacedRef.current || !playOrigin) return;
      playTelemetrySentRef.current = true;
      client.reportPlaybackEvent({
        origin: playOrigin,
        status: 'abandoned',
        scene_id: sceneId,
        error_kind: exitStageRef.current,
        via: viaRef.current,
        ...finishAttempt(sceneId, playOrigin),
      });
    },
    // Jeden cleanup na ekran, wartosci z refow.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  return (
    <View style={styles.root} onLayout={onLayout}>
      {/* Hidden status bar, full-bleed video w landscape bez 24px paska systemu. */}
      <StatusBar hidden />

      <VideoView
        style={styles.video}
        player={player}
        allowsFullscreen={false}
        allowsPictureInPicture
        nativeControls={false}
        contentFit={videoFit}
      />

      {/* Gesture warstwa nad video ale POD controls overlay, controls.pointerEvents=
          'box-none' przepuszcza taps poza buttons na to. Po zablokowaniu tylko tapniecie,
          ktore pokazuje przycisk odblokowania. */}
      <GestureDetector gesture={locked ? lockTap : composedGesture}>
        <Animated.View style={StyleSheet.absoluteFill} collapsable={false} />
      </GestureDetector>

      {/* Glosnosc w trakcie przesuwania po prawej stronie. */}
      {volumeHud !== null && (
        <View pointerEvents="none" style={[styles.volumeHud, { right: 18 + insets.right }]}>
          <Text style={styles.volumeHudIcon}>{volumeHud < 0.01 ? '🔇' : '🔊'}</Text>
          <View style={styles.volumeHudTrack}>
            <View style={[styles.volumeHudFill, { height: `${Math.round(volumeHud * 100)}%` }]} />
          </View>
          <Text style={styles.volumeHudText}>{Math.round(volumeHud * 100)}</Text>
        </View>
      )}

      {fitHint && (
        <View pointerEvents="none" style={styles.centerToast}>
          <Text style={styles.centerToastText}>{fitHint}</Text>
        </View>
      )}

      {locked && unlockHint && (
        <View style={[styles.unlockWrap, { bottom: 40 + insets.bottom }]} pointerEvents="box-none">
          <Pressable onPress={unlockScreen} hitSlop={12} style={styles.unlockPill}>
            <Text style={styles.unlockPillText}>🔓  Tap to unlock</Text>
          </Pressable>
        </View>
      )}

      {/* Pan-seek preview bubble (swipe horizontal scrub), pokazuje target time + delta. */}
      {panSeekTarget !== null && (
        <View pointerEvents="none" style={styles.panSeekBubble}>
          <Text style={styles.panSeekTime}>{clock(panSeekTarget)}</Text>
          <Text style={styles.panSeekDelta}>
            {(() => {
              const delta = Math.round(panSeekTarget - panStartTimeRef.current);
              return delta >= 0 ? `+${delta}s` : `${delta}s`;
            })()}
          </Text>
        </View>
      )}

      {/* Seek hint popup (−10s / +10s) */}
      {seekHint && (
        <View
          pointerEvents="none"
          style={[
            styles.seekBubble,
            seekHint === 'left' ? styles.seekBubbleLeft : styles.seekBubbleRight,
          ]}
        >
          <Text style={styles.seekBubbleText}>
            {seekHint === 'left' ? '« ' : ''}
            {seekDelta > 0 ? `+${seekDelta}` : seekDelta}s
            {seekHint === 'right' ? ' »' : ''}
          </Text>
        </View>
      )}

      {/* 2× speed pill */}
      {speedActive && (
        <View pointerEvents="none" style={styles.speedPill}>
          <Text style={styles.speedPillText}>▶▶ 2×</Text>
        </View>
      )}

      {/* Controls overlay, pointerEvents box-none żeby gesture overlay pod spodem
          dalej dostawał taps poza interactive elements (back, play, scrubber). */}
      <Animated.View
        pointerEvents={controlsVisible && !locked ? 'box-none' : 'none'}
        style={[StyleSheet.absoluteFill, { opacity: fade }]}
      >
        <View style={styles.controlsTop} pointerEvents="box-none">
          <Pressable onPress={() => nav.goBack()} hitSlop={16} style={styles.iconBtn}>
            <Text style={styles.iconText}>←</Text>
          </Pressable>
          {title ? (
            <Text style={styles.titleText} numberOfLines={1}>
              {title}
            </Text>
          ) : (
            <View style={{ flex: 1 }} />
          )}
          {qualityLinks && qualityLinks.length > 1 ? (
            <Pressable onPress={() => setQualityOpen(true)} hitSlop={16} style={styles.iconBtn}>
              <Text style={styles.iconText}>⚙</Text>
            </Pressable>
          ) : null}
          {castTarget && castAvailable ? (
            <CastControl
              target={castTarget}
              title={title}
              startTimeSec={player.currentTime || 0}
              onCastStarted={onCastStarted}
            />
          ) : null}
          <Pressable onPress={copyLink} hitSlop={16} style={styles.iconBtn}>
            <Text style={styles.iconText}>🔗</Text>
          </Pressable>
          <Pressable onPress={toggleMute} hitSlop={16} style={styles.iconBtn}>
            <Text style={styles.iconText}>{muted ? '🔇' : '🔊'}</Text>
          </Pressable>
        </View>

        {!isSeeking && (
          <View style={styles.controlsCenter} pointerEvents="box-none">
            <Pressable onPress={togglePlay} hitSlop={20} style={styles.playBtn}>
              <Text style={styles.playBtnText}>{isPlaying ? '❚❚' : '▶'}</Text>
            </Pressable>
          </View>
        )}

        <View
          style={[
            styles.controlsBottom,
            {
              paddingBottom: 18 + insets.bottom,
              paddingLeft: 14 + insets.left,
              paddingRight: 14 + insets.right,
            },
          ]}
          pointerEvents="box-none"
        >
          <View style={styles.scrubRow} pointerEvents="box-none">
            <Text style={styles.timeText}>{clock(displayedTime)}</Text>
            <GestureDetector gesture={scrubGesture}>
              <View style={styles.scrubTouchArea} onLayout={scrubBarLayout} collapsable={false}>
                <View style={[styles.scrubTrack, scrubX !== null && styles.scrubTrackActive]} />
                <View
                  style={[
                    styles.scrubBuffered,
                    scrubX !== null && styles.scrubTrackActive,
                    { width: `${bufferedRatio * 100}%` },
                  ]}
                />
                <View
                  style={[
                    styles.scrubFill,
                    scrubX !== null && styles.scrubTrackActive,
                    { width: `${displayRatio * 100}%` },
                  ]}
                />
                <View
                  style={[
                    styles.scrubThumb,
                    scrubX !== null && styles.scrubThumbActive,
                    { left: `${displayRatio * 100}%` },
                  ]}
                />
                {/* Dymek z czasem nad palcem, gdy przesuwasz pasek. */}
                {scrubX !== null && (
                  <View pointerEvents="none" style={[styles.scrubBubble, { left: `${displayRatio * 100}%` }]}>
                    <Text style={styles.scrubBubbleText}>{clock(displayedTime)}</Text>
                  </View>
                )}
              </View>
            </GestureDetector>
            <Text style={styles.timeText}>{clock(dur)}</Text>
          </View>
          <View style={styles.buttonRow} pointerEvents="box-none">
            <Pressable onPress={lockScreen} hitSlop={12} style={styles.rowBtn}>
              <Text style={styles.rowBtnIcon}>🔒</Text>
            </Pressable>
            <Pressable onPress={cycleFit} hitSlop={12} style={styles.rowPill}>
              <Text style={styles.rowPillText}>{FIT_LABEL[videoFit]}</Text>
            </Pressable>
            <View style={{ flex: 1 }} />
            {isScene ? (
              <>
                <Pressable onPress={openSimilar} hitSlop={12} style={styles.rowPill}>
                  <Text style={styles.rowPillText}>Similar</Text>
                </Pressable>
                <Pressable onPress={goNext} hitSlop={12} style={styles.rowPill}>
                  <Text style={styles.rowPillText}>Next ⏭</Text>
                </Pressable>
              </>
            ) : null}
            <Pressable onPress={toggleFullscreen} hitSlop={12} style={styles.rowBtn}>
              <Text style={styles.rowBtnIcon}>{isLandscape ? '⤬' : '⛶'}</Text>
            </Pressable>
          </View>
        </View>
      </Animated.View>

      {/* Karta "Up next" po koncu sceny. */}
      {upNext && !locked && (
        <View style={[styles.upNextCard, { bottom: 128 + insets.bottom, right: 14 + insets.right }]}>
          <Text style={styles.upNextLabel}>
            {countdown !== null ? `Up next in ${countdown}` : 'Up next'}
          </Text>
          <Text style={styles.upNextTitle} numberOfLines={2}>
            {upNext.title}
          </Text>
          {upNext.performers.length > 0 ? (
            <Text style={styles.upNextSub} numberOfLines={1}>
              {upNext.performers.map((p) => p.canonical_name).join(', ')}
            </Text>
          ) : null}
          <View style={styles.upNextBtns}>
            <Pressable onPress={() => playNext(upNext)} style={[styles.upNextBtn, styles.upNextBtnPrimary]}>
              <Text style={styles.upNextBtnText}>Play now</Text>
            </Pressable>
            <Pressable
              onPress={() => {
                setCountdown(null);
                setUpNext(null);
              }}
              style={styles.upNextBtn}
            >
              <Text style={styles.upNextBtnText}>Cancel</Text>
            </Pressable>
          </View>
        </View>
      )}

      {similarOpen ? (
        <View style={StyleSheet.absoluteFill}>
          <Pressable style={StyleSheet.absoluteFill} onPress={() => setSimilarOpen(false)} accessibilityLabel="Close" />
          <View
            style={[
              styles.similarSheet,
              { paddingBottom: 14 + insets.bottom, paddingLeft: 14 + insets.left, paddingRight: 14 + insets.right },
            ]}
          >
            <View style={styles.similarHead}>
              <Text style={styles.similarTitle}>Similar scenes</Text>
              <Pressable onPress={() => setSimilarOpen(false)} hitSlop={14}>
                <Text style={styles.iconText}>✕</Text>
              </Pressable>
            </View>
            {similar === null ? (
              <ActivityIndicator color={theme.fg} style={{ height: 150 }} />
            ) : similar.length === 0 ? (
              <Text style={styles.similarEmpty}>No similar scenes found.</Text>
            ) : (
              <FlatList
                horizontal
                data={similar}
                keyExtractor={(s) => s.id}
                showsHorizontalScrollIndicator={false}
                contentContainerStyle={{ gap: 10 }}
                renderItem={({ item }) => {
                  const thumb = item.playback_sources.find((p) => p.thumbnail_url)?.thumbnail_url;
                  const len = durationLabel(item.duration_sec);
                  return (
                    <Pressable
                      style={({ pressed }) => [styles.similarCard, pressed && { opacity: 0.7 }]}
                      onPress={() => {
                        setSimilarOpen(false);
                        playNext(item);
                      }}
                    >
                      <View style={[styles.similarThumb, item.finished && { opacity: 0.5 }]}>
                        <Thumb url={thumb} style={StyleSheet.absoluteFillObject} />
                        {len ? (
                          <View style={styles.similarDur}>
                            <Text style={styles.similarDurText}>{len}</Text>
                          </View>
                        ) : null}
                      </View>
                      <Text style={styles.similarCardTitle} numberOfLines={2}>
                        {item.title}
                      </Text>
                    </Pressable>
                  );
                }}
              />
            )}
          </View>
        </View>
      ) : null}

      {qualityOpen && qualityLinks ? (
        // quality-picker-overlay: lista jakości nad wideo. Bez Modala, Androidowy
        // AlertDialog renderuje max 3 przyciski, a jakości bywa więcej.
        <View style={styles.overlay}>
          <Text style={styles.overlayText}>Quality</Text>
          {qualityLinks.map((q) => {
            const on = (activeQuality ?? '') === q.label || (!activeQuality && q.url === url);
            return (
              <Pressable
                key={q.label + q.url}
                onPress={() => switchQuality(q)}
                style={{ paddingVertical: 10, paddingHorizontal: 22 }}
              >
                <Text style={[styles.overlayText, on && { color: theme.accentGlow, fontWeight: '700' }]}>
                  {on ? '✓ ' : ''}{q.label}
                </Text>
              </Pressable>
            );
          })}
          <Pressable onPress={() => setQualityOpen(false)} style={{ paddingVertical: 10 }}>
            <Text style={styles.overlayText}>Cancel</Text>
          </Pressable>
        </View>
      ) : null}
      {status === 'loading' && (
        <View style={styles.overlay} pointerEvents="none">
          <ActivityIndicator color={theme.fg} size="large" />
          <Text style={styles.overlayText}>{title ?? 'Loading…'}</Text>
        </View>
      )}
      {status === 'error' && !recoveryPending && (
        <View style={styles.overlay}>
          <Text style={styles.errorTitle}>
            {errorGone ? 'Source no longer available' : errorBlocked ? 'Blocked on your network' : 'Playback failed'}
          </Text>
          <Text style={styles.errorBody}>
            {errorGone
              ? 'The host returned 404/410, this video was removed.'
              : errorBlocked
                ? 'The connection to the video server was cut off. This usually means your internet provider or country blocks this site. Try another source, or turn on a VPN and play it again.'
                : (playerError?.message ?? 'The stream did not start.')}
          </Text>
          <View style={styles.errorBtnRow}>
            {canMark && !errorBlocked && (
              <Pressable style={[styles.btn, styles.btnDanger]} onPress={markBroken} disabled={markBusy}>
                <Text style={styles.btnText}>{markBusy ? 'Marking…' : 'Mark broken'}</Text>
              </Pressable>
            )}
            <Pressable style={styles.btn} onPress={() => nav.goBack()}>
              <Text style={styles.btnText}>Back</Text>
            </Pressable>
          </View>
        </View>
      )}
      {recoveryPending && (
        <View style={styles.overlay} pointerEvents="none">
          <ActivityIndicator color={theme.fg} size="large" />
          <Text style={styles.overlayText}>
            {fallbackEmbedUrl && !didFallbackWebViewRef.current
              ? 'Native player failed, switching to embed…'
              : 'Reconnecting…'}
          </Text>
        </View>
      )}
    </View>
  );
}
