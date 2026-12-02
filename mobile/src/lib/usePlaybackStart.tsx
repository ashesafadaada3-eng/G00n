/**
 * Start odtwarzania jednego źródła, wspólny dla sceny (SceneDetail) i filmu (MovieDetail).
 *
 * Wcześniej film miał własną, krótszą kopię: bez domyślnej jakości i wyboru jakości, bez
 * obsługi 410 (martwy link) i 503 (chwilowy problem hostera), bez trybu strony, a "otwórz
 * w przeglądarce" odpalał Chrome zamiast przeglądarki diagnostycznej. Różnice, które
 * zostają celowo:
 * - film z kilkoma częściami (paradisehill) dostaje wybór części zamiast jakości;
 * - telemetria filmu ma via='movie' (tak liczy ją backend), sceny 'phone' albo 'backend';
 * - zapasowy WebView filmu to strona hostera (page_url filmu to embed hostera); scena tuba
 *   bez embedu NIE spada na stronę tuba, tylko Player robi ponowny resolve;
 * - błąd resolve sceny otwiera stronę tuba w przeglądarce, filmu tylko mówi o błędzie;
 * - zapis "zaczęte" (Continue watching) robi tylko scena (`onStarted`).
 */
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQueryClient } from '@tanstack/react-query';
import React from 'react';
import { Alert, Linking } from 'react-native';
import { ApiError } from '../api';
import { useClient } from '../ClientContext';
import type { RootStackParamList } from '../navigation';
import { usePreferences } from '../PreferencesContext';
import { dropScenesFromLists } from '../SceneActionsContext';
import { PlaybackQualityModal, pickByDefaultQuality } from '../screens/PlaybackQualityModal';
import type { PlaybackSource, StreamLink } from '../types';
import { isGetFileUrl, resolveGetFilePage } from './getfileResolver';
import { beginAttempt, dropAttempt, finishAttempt, noteAttemptHoster, pauseAttempt, resumeAttempt } from './playAttempt';
import { prefersPageMode } from './pageMode';
import { PHONE_RESOLVERS, phoneResolverFor } from './phoneResolvers';
import { prefersProxyMode } from './proxyMode';

// 'proxy': od razu proxy z serwera, bez proby bezposredniej (lib/proxyMode.ts).
type Via = 'phone' | 'backend' | 'proxy';

function hostOf(url: string | null | undefined): string | undefined {
  try {
    return url ? new URL(url).hostname : undefined;
  } catch {
    return undefined;
  }
}

export function usePlaybackStart({
  kind,
  entityId,
  title,
  durationSec,
  source,
  onStarted,
  preferBest = false,
  replaceScreen,
}: {
  kind: 'scene' | 'movie';
  /** Id sceny albo filmu (Player trzyma je jako `sceneId`, `entityKind` mówi które). */
  entityId: string;
  /** Tytuł w playerze: scena podaje origin źródła, film swój tytuł. */
  title: string;
  durationSec: number | null;
  source: PlaybackSource;
  onStarted?: () => void;
  /** Przy ustawieniu "Ask" weź najwyższą jakość bez pytania. Następny film po końcu
   *  sceny ma lecieć sam, lista jakości w środku rozbijała ciągłe oglądanie. */
  preferBest?: boolean;
  /** true w chwili startu: odtwarzacz PODMIENIA biezacy ekran (tryb "Tap to play", wstecz
   *  wraca od razu na liste). Ref, bo wybor jakosci konczy start w pozniejszym renderze. */
  replaceScreen?: React.MutableRefObject<boolean>;
}) {
  const client = useClient();
  const queryClient = useQueryClient();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  const { defaultQuality } = usePreferences();
  const [resolving, setResolving] = React.useState(false);
  const [qualityLinks, setQualityLinks] = React.useState<StreamLink[] | null>(null);
  const [qualityVia, setQualityVia] = React.useState<Via>('backend');
  const [parts, setParts] = React.useState<StreamLink[] | null>(null);
  const isMovie = kind === 'movie';
  const goPlayer = (params: RootStackParamList['Player']) =>
    replaceScreen?.current ? nav.replace('Player', params) : nav.navigate('Player', params);
  const started = () => onStarted?.();
  // Proba konczy sie przed odtwarzaczem: blad startu albo anulowany wybor (22.11.2026). Dotad
  // tylko dropAttempt, bez sladu w telemetrii. 'abandoned' nie liczy sie w rankingu linkow.
  const endAttempt = (status: 'error' | 'abandoned', kind: string, detail?: string) => {
    client.reportPlaybackEvent({
      origin: source.origin,
      status,
      scene_id: entityId,
      error_kind: kind,
      error_detail: detail ? detail.slice(0, 512) : undefined,
      via: isMovie ? 'movie' : undefined,
      ...finishAttempt(entityId, source.origin),
    });
  };
  const via = (v: Via) => (isMovie ? 'movie' : v === 'proxy' ? 'proxy-mem' : v);
  const refererHost = isMovie ? undefined : hostOf(source.page_url);
  const playerBase = {
    sceneId: entityId,
    origin: source.origin,
    playbackId: source.id,
    durationSec,
    title,
    entityKind: isMovie ? ('movie' as const) : undefined,
  };
  // Zapasowy WebView filmu: strona hostera (page_url filmu to jego embed).
  const movieFallbackEmbed = isMovie ? source.embed_url || source.page_url || undefined : undefined;

  // Po oznaczeniu źródła jako martwe: szczegóły od nowa, listy scen przy następnym wejściu.
  const invalidateEntity = () => {
    if (isMovie) {
      queryClient.invalidateQueries({ queryKey: ['movie', entityId] });
    } else {
      queryClient.invalidateQueries({ queryKey: ['scene', entityId] });
      queryClient.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
    }
  };

  // Jeden link → graj; kilka → domyślna jakość usera, a bez dopasowania wybór jakości
  // (albo najwyższa, gdy `preferBest`; 2160 = największa nie wyższa niż 4K).
  const pickAuto = (list: StreamLink[]): StreamLink | null =>
    list.length === 1
      ? list[0]
      : pickByDefaultQuality(list, defaultQuality) ?? (preferBest ? pickByDefaultQuality(list, 2160) : null);

  const openUrl = async (url: string) => {
    // Strony w apce (przegladarka incognito pod blokada i FLAG_SECURE), nie w Chrome: tam
    // trafialy do zwyklej historii przegladania (przeglad kodu 2.11.2026).
    if (/^https?:\/\//i.test(url)) {
      nav.navigate('DiagnosticBrowser', { url });
      return;
    }
    if (!(await Linking.canOpenURL(url))) {
      Alert.alert('Cannot open', url);
      return;
    }
    await Linking.openURL(url);
  };

  // WebView sceny bez `via`: Player liczy go wtedy jako 'webview' (tak jest w telemetrii).
  const openWebView = (url: string, fallbackProxyUrl?: string, altEmbedUrls?: string[]) => {
    noteAttemptHoster(entityId, source.origin, url);
    goPlayer({
      ...playerBase,
      url,
      refererHost,
      mode: 'webview',
      via: isMovie ? 'movie' : undefined,
      fallbackProxyUrl,
      altEmbedUrls: altEmbedUrls && altEmbedUrls.length > 0 ? altEmbedUrls : undefined,
    });
  };
  // Embed rozwiazywany na telefonie z zapasem przez proxy (mixdrop, app/api/playback.py).
  const embedProxy = (link?: StreamLink) => (link?.raw as { proxy_url?: string } | undefined)?.proxy_url;

  // Natywny player (expo-video / ExoPlayer) z nagłówkami (Referer/UA) dla CDN-ów, które bez
  // nich blokują. Najpierw bezpośredni adres CDN (zero ruchu przez VPS), proxy jako zapas.
  const openAsVideo = async (
    link: StreamLink,
    fallbackEmbedUrl: string | undefined,
    allLinks: StreamLink[] | undefined,
    v: Via,
  ) => {
    // Tryb proxy (lib/proxyMode.ts): adres z serwera, bez proby bezposredniej, ktora na tym
    // telefonie i tak pada.
    const proxyFirst = v === 'proxy' && !!link.stream_url;
    let initialUrl = proxyFirst ? link.stream_url! : link.direct_url || link.stream_url!;
    const isDirect = !proxyFirst && !!link.direct_url && initialUrl === link.direct_url;
    // hdporn.gg/fullmovies.xxx: get_file z backendu jest związany z IP VPS, telefon dostaje
    // 410 i przechodzi na proxy. Stronę pobiera telefon, ExoPlayer gra bezpośrednio. Link
    // z resolvera na telefonie jest już związany z IP telefonu (rule34video, 008e261d).
    if (isDirect && v !== 'phone' && isGetFileUrl(initialUrl)) {
      const ref = link.headers?.Referer || (refererHost ? `https://${refererHost}/` : undefined);
      const resolved = await resolveGetFilePage(source.page_url, link.quality, ref);
      if (resolved) initialUrl = resolved;
    }
    goPlayer({
      ...playerBase,
      url: initialUrl,
      // Link z resolvera to plik wideo, nawet gdy adres wyglada na strone. KVS (watchporn,
      // freshporno, neporn, yespornvip) oddaje mp4 spod remote_control.php, a odgadywanie
      // po adresie puszczalo te sceny przez WebView: drugie pobranie, kilka sekund dluzej
      // i bez wyboru jakosci (2.11.2026, ok. 3,6 tys. odtworzen w 2 tygodnie).
      mode: 'video',
      // Tuby resolwowane na telefonie: Player po błędzie startu pobiera stronę jeszcze raz
      // (świeży token, bieżące IP).
      resolvePageUrl: source.origin in PHONE_RESOLVERS ? source.page_url : undefined,
      refererHost,
      headers: isDirect && link.headers ? link.headers : undefined,
      fallbackProxyUrl: isDirect ? link.stream_url || undefined : undefined,
      fallbackEmbedUrl,
      via: via(v),
      qualityLinks:
        allLinks && allLinks.length > 1
          ? allLinks
              .map((l) => ({
                label: l.quality || 'auto',
                url: (proxyFirst ? l.stream_url : l.direct_url || l.stream_url) || '',
                headers: proxyFirst ? undefined : l.headers || undefined,
                // Chromecast po zmianie jakosci: proxy tej jakosci (jak fallbackProxyUrl wyzej).
                proxyUrl: !proxyFirst && l.direct_url ? l.stream_url || undefined : undefined,
              }))
              .filter((l) => !!l.url)
          : undefined,
    });
  };

  const start = async () => {
    // Scena spoza tubów (brak ekstraktora): strona albo strumień w przeglądarce.
    const isTube = source.origin.startsWith('tube:') || source.origin.startsWith('pornapp:');
    if (!isMovie && !isTube) {
      try {
        started();
        await openUrl(source.stream_url || source.embed_url || source.page_url);
      } catch (e) {
        Alert.alert('Failed to open', e instanceof Error ? e.message : String(e));
      }
      return;
    }

    // Zegar rankingu zrodel (lib/playAttempt.ts): od tapniecia do pierwszej klatki.
    beginAttempt(entityId, source.origin);

    // Ten telefon dostał już 403 na tym źródle (lib/pageMode.ts): od razu do strony, bez
    // kilkunastu sekund nieudanych prób w ExoPlayerze.
    if (await prefersPageMode(source.origin)) {
      started();
      goPlayer({
        ...playerBase,
        url: source.page_url,
        refererHost: hostOf(source.page_url),
        mode: 'webview',
        inPage: true,
        via: 'page',
      });
      return;
    }

    // Na tym telefonie bezposredni link tego zrodla nie gra (lib/proxyMode.ts, sxyprn): bez
    // resolvera na telefonie, od razu backend i jego proxy.
    // Filmy z tubow (od 23.11.2026) ida ta sama droga co sceny tego tuba.
    const proxyFirst = (!isMovie || isTube) && (await prefersProxyMode(source.origin));
    const backendVia: Via = proxyFirst ? 'proxy' : 'backend';

    // Resolve na telefonie dla tubów i hosterów wiążących adres z IP (lib/phoneResolvers.ts).
    // Pusto albo błąd: spadamy na backend.
    const phoneResolver = proxyFirst ? undefined : phoneResolverFor(source.origin);
    if (phoneResolver) {
      setResolving(true);
      try {
        const links = await phoneResolver(source.page_url || source.embed_url || '');
        if (links.length > 0) {
          started();
          const pick = pickAuto(links);
          if (pick) {
            await openAsVideo(pick, source.page_url || source.embed_url || undefined, undefined, 'phone');
          } else {
            pauseAttempt();
            setQualityVia('phone');
            setQualityLinks(links);
          }
          return;
        }
      } catch {
        // backend niżej
      } finally {
        setResolving(false);
      }
    }

    setResolving(true);
    try {
      const res = isMovie
        ? await client.resolveMoviePlayback(entityId, source.id)
        : await client.resolvePlayback(entityId, source.id);
      const all = res.links || [];

      // Film w kilku częściach (paradisehill `videoList`): każda część to osobny link
      // z `raw.part_label`. Wybór w przewijanym modalu, bo androidowy Alert mieści 3 przyciski.
      const partLinks = isMovie
        ? all.filter((l) => l.raw && typeof l.raw === 'object' && (l.raw as any).part_label)
        : [];
      if (partLinks.length > 1) {
        pauseAttempt();
        setParts(partLinks);
        return;
      }

      // Ten sam link bywa podany dwa razy z inną etykietą jakości.
      const seen = new Set<string>();
      const unique = all.filter((l) => {
        const key = l.stream_url || l.embed_url || '';
        if (!key || seen.has(key)) return false;
        seen.add(key);
        return true;
      });
      const directLinks = unique.filter((l) => !!l.stream_url);
      const embedLinks = unique.filter((l) => !l.stream_url && !!l.embed_url);

      if (directLinks.length === 0 && embedLinks.length === 0) {
        if (isMovie && source.page_url) {
          started();
          openWebView(source.page_url);
          return;
        }
        endAttempt('error', 'no_links');
        Alert.alert('No stream', 'The site did not return a video link, opening its page.');
        await openUrl(source.page_url);
        return;
      }

      // Bez bezpośredniego wideo: embed w naszym WebView (Chrome przechodzi przez WAF i
      // odciski JA3 hosterów, które blokują ExoPlayera). Pierwszy embed, bo ekstraktor
      // sortuje hostery resolwowalne natywnie na przód (supjav: voe.sx pierwszy). Reszta
      // idzie jako zapas: gdy pierwszy padnie (blokada sieci, 404), Player bierze następny.
      if (directLinks.length === 0) {
        started();
        const first = embedLinks[0]?.embed_url || res.best?.embed_url!;
        const rest = embedLinks.map((l) => l.embed_url!).filter((u) => u !== first);
        openWebView(first, embedProxy(embedLinks[0]), rest);
        return;
      }

      // Zapasowy embed, gdy ExoPlayer dostanie 403 (CDN związany z IP). Scena tuba bez
      // embedu go nie dostaje: Player robi wtedy świeży resolve przez backend
      // (BACKEND_RERESOLVE_ORIGINS), zostając przy natywnym strumieniu.
      const fallbackEmbedUrl = embedLinks[0]?.embed_url || res.best?.embed_url || movieFallbackEmbed;
      const autoPick = pickAuto(directLinks);
      if (autoPick) {
        started();
        await openAsVideo(autoPick, fallbackEmbedUrl, directLinks, backendVia);
        return;
      }
      pauseAttempt();
      setQualityVia(backendVia);
      setQualityLinks(directLinks);
    } catch (e) {
      // Zdarzenie tam, gdzie serwer go nie zapisuje (22.11.2026): 410 (oznaczone martwe),
      // blad po stronie telefonu (siec, limit czasu) i wszystkie bledy filmow. 502 i 503 scen
      // serwer zapisuje sam (resolve_http, resolve_none, resolve_timeout), bez dubli.
      const code = e instanceof ApiError ? e.status : undefined;
      if (code === 410) endAttempt('error', 'gone', 'resolve 410');
      else if (code !== undefined && (!isMovie || isTube) && (code === 502 || code === 503 || code === 428)) dropAttempt();
      else if (code !== undefined) endAttempt('error', 'resolve_http', `resolve ${code}`);
      else endAttempt('error', 'resolve_client', e instanceof Error ? e.message : String(e));
      // 410: backend oznaczył źródło jako martwe (hoster mówi "usunięte" albo strona 404).
      if (e instanceof ApiError && e.status === 410) {
        Alert.alert('Dead link', "The site removed this video. We marked the source, you won't see it again.");
        invalidateEntity();
        return;
      }
      // 503: chwilowy problem hostera; źródła nie oznaczamy, kolejne kliknięcie pewnie zadziała.
      if (e instanceof ApiError && e.status === 503) {
        Alert.alert('Try again', 'Temporary problem with the host. Tap Play again in a moment.');
        return;
      }
      if (isMovie) {
        Alert.alert('Resolve failed', e instanceof Error ? e.message : String(e));
        return;
      }
      Alert.alert(
        'Resolve failed',
        (e instanceof Error ? e.message : String(e)) + '\n\nFallback: opening source page.',
      );
      try {
        await openUrl(source.page_url);
      } catch {
        // alert już był
      }
    } finally {
      setResolving(false);
    }
  };

  const onSelectQuality = async (link: StreamLink) => {
    const list = qualityLinks;
    resumeAttempt();
    setQualityLinks(null);
    try {
      started();
      if (link.stream_url) await openAsVideo(link, movieFallbackEmbed, list || undefined, qualityVia);
      else if (link.embed_url) openWebView(link.embed_url, embedProxy(link));
    } catch (e) {
      Alert.alert('Failed to open', e instanceof Error ? e.message : String(e));
    }
  };

  const onSelectPart = (p: StreamLink) => {
    resumeAttempt();
    setParts(null);
    const pDirect = p.direct_url;
    const pIsDirect = !!pDirect && pDirect !== p.stream_url;
    goPlayer({
      ...playerBase,
      title: `${title}: ${(p.raw as any)?.part_label ?? p.quality}`,
      url: pDirect || p.stream_url || p.embed_url || source.page_url,
      mode: pDirect || p.stream_url ? 'video' : 'webview',
      headers: pIsDirect && p.headers ? p.headers : undefined,
      fallbackProxyUrl: pIsDirect ? p.stream_url || undefined : undefined,
      fallbackEmbedUrl: p.embed_url || movieFallbackEmbed,
      via: 'movie',
    });
  };

  // Długie przytrzymanie: podgląd strony w przeglądarce diagnostycznej (bez sesji i historii
  // usera) albo oznaczenie linku jako złego.
  const onLongPress = () => {
    const name = source.origin.includes(':') ? source.origin.split(':').slice(1).join(':') : source.origin;
    Alert.alert(isMovie ? source.origin : name, 'What do you want to do with this link?', [
      {
        text: 'Open in browser (incognito)',
        onPress: () => {
          const url = source.page_url || source.embed_url || source.stream_url;
          if (url) nav.navigate('DiagnosticBrowser', { url });
          else Alert.alert('No URL', 'This playback has no page_url to open.');
        },
      },
      {
        text: 'Mark as invalid',
        style: 'destructive',
        onPress: async () => {
          try {
            if (isMovie) await client.markMoviePlaybackDead(entityId, source.id);
            else await client.markPlaybackDead(entityId, source.id);
            invalidateEntity();
          } catch (e) {
            // 409: ostatnie źródło, a serwer widzi je żywe (np. zwiastun zamiast pełnej sceny,
            // zgłoszenie dfef6bc3). Mówimy dlaczego; scenę można ukryć w całości.
            if (e instanceof ApiError && e.status === 409) {
              if (isMovie) {
                Alert.alert('Link kept', "This is the movie's only link and it still works on our server, so it stays.");
                return;
              }
              Alert.alert(
                'Link kept',
                "This is the scene's only link and it still works on our server, so it stays. If it plays the wrong video or only a trailer, hide the whole scene.",
                [
                  { text: 'Keep', style: 'cancel' },
                  {
                    text: 'Hide scene',
                    style: 'destructive',
                    onPress: async () => {
                      try {
                        await client.hideScene(entityId);
                        dropScenesFromLists(queryClient, [entityId]);
                        nav.goBack();
                      } catch (err) {
                        Alert.alert('Failed', err instanceof Error ? err.message : String(err));
                      }
                    },
                  },
                ],
              );
              return;
            }
            Alert.alert('Failed', e instanceof Error ? e.message : String(e));
          }
        },
      },
      { text: 'Cancel', style: 'cancel' },
    ]);
  };

  const modals = (
    <>
      <PlaybackQualityModal
        visible={qualityLinks !== null}
        links={qualityLinks ?? []}
        onSelect={onSelectQuality}
        onCancel={() => {
          endAttempt('abandoned', 'quality');
          setQualityLinks(null);
        }}
      />
      <PlaybackQualityModal
        visible={parts !== null}
        links={parts ?? []}
        title="Select part"
        preserveOrder
        onSelect={onSelectPart}
        onCancel={() => {
          endAttempt('abandoned', 'part');
          setParts(null);
        }}
      />
    </>
  );

  return { start, resolving, onLongPress, modals };
}
