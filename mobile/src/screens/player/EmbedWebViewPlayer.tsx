import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { allowScreenOff, keepScreenOn } from '../../lib/keepAwake';
import React from 'react';
import { ActivityIndicator, Alert, Pressable, Text, View } from 'react-native';
import { WebView, type WebViewMessageEvent } from 'react-native-webview';
import { useClient } from '../../ClientContext';
import type { RootStackParamList } from '../../navigation';
import { theme } from '../../theme';
import { rememberPageMode } from '../../lib/pageMode';
import { finishAttempt, noteAttemptHoster, peekAttemptMs, switchAttemptHoster } from '../../lib/playAttempt';
import { DESKTOP_UA } from '../../lib/hosterCommon';
import { useMarkSourceBroken, type RouteParams } from './common';
import { DOOD_OVERLAY_JS, AD_HOSTS, IN_PAGE_JS, INJECTED_JS, PAGE_PLAYING_JS } from './injections';
import { styles } from './styles';

function hostOf(u: string): string {
  try {
    return new URL(u).hostname;
  } catch {
    return '';
  }
}

export function EmbedWebViewPlayer({ params }: { params: RouteParams }) {
  const client = useClient();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Player'>>();
  const { url, sceneId, entityKind, durationSec, refererHost } = params;
  const inPage = !!params.inPage;
  // Drugie wejscie po padnietym natywnym playerze z adresem stad: tylko strona, bez cichego
  // resolvera i bez wyciagania adresu, inaczej ten sam adres wracalby do ExoPlayera w kolko.
  const noExtract = !!params.noExtract;
  // Tryb "w stronie": wideo gra w WebView, sukces zglasza strona, gdy <video> ruszy.
  const [pagePlaying, setPagePlaying] = React.useState(false);
  const pagePlayingRef = React.useRef(false);
  // Telemetria (22.11.2026): jedno zdarzenie konczace na ekran. Wyjscie bez filmu, strona bez
  // adresu, blad sieci i 404 dawaly dotad zero wierszy, wiec takie zrodla wygladaly na zdrowe.
  const terminalSentRef = React.useRef(false);
  // Podmiana na natywny Player (adres wyciagniety albo z resolvera): wynik zglosi tamten ekran.
  const replacedRef = React.useRef(false);
  // Chwila, w ktorej film ruszyl w samej stronie (od tapniecia); sukces idzie przy wyjsciu,
  // bo do tego czasu strona moze jeszcze oddac adres do natywnego odtwarzacza.
  const pagePlayMsRef = React.useRef<number | undefined>(undefined);
  const lastHttpRef = React.useRef<number | null>(null);
  const stageRef = React.useRef({ reveal: false, waits: false, hint: false, resolving: false });

  // Keep-screen-on dla ścieżki WebView: nie mamy tu sygnału play/pause (wideo gra
  // wewnątrz strony hostera), więc trzymamy wake-lock przez cały czas życia ekranu.
  React.useEffect(() => {
    keepScreenOn();
    return allowScreenOff;
  }, []);
  // Dispatch dla movie vs scene progress endpoint (jak w NativeVideoPlayer).
  const upsertWatchProgress = React.useCallback(
    (body: { position_sec: number; duration_sec?: number; finished?: boolean }) =>
      entityKind === 'movie'
        ? client.upsertMovieProgress(sceneId, body)
        : client.upsertProgress(sceneId, body),
    [client, sceneId, entityKind],
  );
  const [extractedUrl, setExtractedUrl] = React.useState<string | null>(null);
  // Telemetria: adres wyciagniety z tej strony. Gdy WebView byl zapasem po padnietym
  // odtwarzaczu, zostaje slad poprzedniej drogi (np. 'phone>wv').
  const webViewVia = params.via ? `${params.via}>wv`.slice(0, 16) : 'webview';
  const [resolveStatus, setResolveStatus] = React.useState<'idle' | 'pending'>('idle');
  const [skipResolve, setSkipResolve] = React.useState(false);
  // Hoster mowi wprost, ze pliku nie ma (albo plik jest uciety): komunikat zamiast WebView.
  const [gone, setGone] = React.useState(false);
  const [resolveAttempted, setResolveAttempted] = React.useState(false);
  // Anti-ads: trzymamy nieprzezroczysty cover NA WebView dopóki INJECTED_JS nie
  // wyciągnie URL, user nie widzi ad-heavy strony hostera (bug yespornvip "otwiera
  // reklamy" 2026-05-31). WebView gra pod spodem (jest malowany, media leci, scrape
  // łapie CDN). Jeśli po REVEAL_AFTER_MS autoplay nie zaskoczył (host wymaga gestu),
  // odsłaniamy WebView żeby user mógł ręcznie tapnąć play (graceful fallback).
  // Bez wyciagania nie ma na co czekac pod zaslona.
  const [revealEmbed, setRevealEmbed] = React.useState(inPage || noExtract);
  React.useEffect(() => {
    if (extractedUrl) return;
    const t = setTimeout(() => setRevealEmbed(true), 15000);
    return () => clearTimeout(t);
  }, [extractedUrl]);
  const [geoHintShown, setGeoHintShown] = React.useState(false);
  // Strona czeka na klikniecie w zabezpieczenie (vikingfile, rodzina dood): czas leci po
  // stronie usera, wiec monit o blokadzie w regionie po 25 s tylko zaslanial pole do
  // klikniecia (emulator 22.11.2026, galaxyporn).
  const [waitsForUser, setWaitsForUser] = React.useState(false);
  // Ranking zrodel: host embedu, gdy wchodzimy tu jako zapas po padnietym Playerze.
  React.useEffect(() => {
    noteAttemptHoster(sceneId, params.origin, url);
  }, [sceneId, params.origin, url]);

  const { markBroken, canMark, busy: markBusy } = useMarkSourceBroken(params);
  const sendTerminal = React.useCallback(
    (ev: Parameters<typeof client.reportPlaybackEvent>[0]) => {
      if (terminalSentRef.current) return;
      terminalSentRef.current = true;
      client.reportPlaybackEvent(ev);
    },
    [client],
  );
  // Pozostale hostery tej strony (supjav: voe, fc2stream, evsishere...). Gdy ten sie nie laduje
  // (blokada sieci), oddaje 404 albo jego resolver nie znajduje filmu, bierzemy nastepny zamiast
  // konczyc probe bledem (zgloszenia 1ad80517, e3f50b33: voe.sx zablokowany w sieci usera).
  const altEmbedUrls = params.altEmbedUrls;
  const hasNextHoster = !!altEmbedUrls && altEmbedUrls.length > 0;
  const goNextHoster = React.useCallback(
    (reason: string, detail?: string): boolean => {
      if (!altEmbedUrls || altEmbedUrls.length === 0) return false;
      if (replacedRef.current || terminalSentRef.current) return false;
      const [next, ...rest] = altEmbedUrls;
      replacedRef.current = true;
      if (params.origin) {
        // Nie porazka zrodla (ranking i watchdogi pomijaja 'abandoned'): proba trwa na
        // nastepnym hosterze i to tamten ekran zglosi jej wynik.
        client.reportPlaybackEvent({
          origin: params.origin,
          status: 'abandoned',
          scene_id: sceneId,
          error_kind: 'next_hoster',
          error_detail: `${reason} ${hostOf(url)}${detail ? `: ${detail}` : ''}`.slice(0, 512),
          via: webViewVia,
        });
      }
      switchAttemptHoster(sceneId, params.origin, next);
      nav.replace('Player', {
        url: next,
        sceneId,
        origin: params.origin,
        title: params.title,
        playbackId: params.playbackId,
        entityKind,
        durationSec,
        refererHost,
        mode: 'webview',
        via: params.via,
        altEmbedUrls: rest.length > 0 ? rest : undefined,
      });
      return true;
    },
    [altEmbedUrls, client, params.origin, params.title, params.playbackId, params.via, sceneId, url, webViewVia, nav, entityKind, durationSec, refererHost],
  );
  // WebView main-document 404/410 → strona hostera usunięta (fpo/sxyprn „404
  // którego apka nie potrafi zidentyfikować”, bug a78cc3b6). Pokazujemy overlay
  // z opcją oznaczenia źródła jako broken zamiast surowej 404-strony hostera.
  const [httpDead, setHttpDead] = React.useState<number | null>(null);
  const onHttpError = React.useCallback(
    (e: { nativeEvent?: { statusCode?: number; url?: string } }) => {
      const ne = e?.nativeEvent;
      const code = ne?.statusCode;
      if (!code) return;
      // Tylko główny dokument (ten sam host + ścieżka co załadowany URL), nie
      // false-trigger na 404 ad-subresource/thumbnail z tego samego hosta.
      try {
        const a = new URL(ne!.url || '');
        const b = new URL(url);
        if (a.hostname !== b.hostname || a.pathname !== b.pathname) return;
      } catch {
        if (ne?.url !== url) return;
      }
      if (code !== 404 && code !== 410) {
        // 403 i 5xx bywaja wyzwaniem Cloudflare, ktore samo przechodzi, wiec to nie koniec
        // proby; kod idzie do zdarzenia przy wyjsciu.
        lastHttpRef.current = code;
        return;
      }
      // Plik skasowany na tym hosterze, ale strona ma inne (supjav: 404 na voe, gra fc2stream).
      if (goNextHoster('gone', `webview http ${code}`)) return;
      setHttpDead(code);
      if (params.origin) {
        sendTerminal({
          origin: params.origin,
          status: 'error',
          scene_id: sceneId,
          error_kind: 'gone',
          error_detail: `webview http ${code}`,
          via: webViewVia,
          ...finishAttempt(sceneId, params.origin),
        });
      }
    },
    [url, params.origin, sceneId, webViewVia, sendTerminal, goNextHoster],
  );
  // Blad zaladowania samej strony (DNS, odrzucone polaczenie, zly certyfikat): WebView nie
  // mial dotad onError, wiec pod zaslona zostawala strona bledu i zero wierszy.
  const onLoadError = React.useCallback(
    (e: { nativeEvent?: { code?: number; description?: string; url?: string } }) => {
      const ne = e?.nativeEvent;
      if (goNextHoster('webview_net', `${ne?.code ?? '?'} ${ne?.description ?? ''}`.trim())) return;
      if (!params.origin) return;
      sendTerminal({
        origin: params.origin,
        status: 'error',
        scene_id: sceneId,
        error_kind: 'webview_net',
        error_detail: `${ne?.code ?? '?'} ${ne?.description ?? ''} ${ne?.url ?? ''}`.trim().slice(0, 512),
        via: webViewVia,
        ...finishAttempt(sceneId, params.origin),
      });
    },
    [params.origin, sceneId, webViewVia, sendTerminal, goNextHoster],
  );

  // Geo/ISP-block monit: jeśli po 25s WebView (residential IP usera) nie wyciągnął
  // wideo i nie ma 404/410, to najczęściej źródło jest blokowane w regionie/sieci
  // usera (porndoe itp., sprawdzone: gra z innego residential IP). Jednorazowy monit
  // "to pewnie po Twojej stronie", żeby user nie myślał że apka jest zepsuta.
  React.useEffect(() => {
    if (extractedUrl || pagePlaying || httpDead || geoHintShown || waitsForUser || resolveStatus === 'pending') return;
    const t = setTimeout(() => {
      setGeoHintShown(true);
      // Tryb strony zglasza od razu; pozostale przy wyjsciu ('webview_no_url'), bo strona moze
      // jeszcze oddac adres albo zagrac.
      if (inPage && params.origin) {
        sendTerminal({
          origin: params.origin,
          status: 'error',
          scene_id: sceneId,
          error_kind: 'page_no_play',
          via: 'page',
          ...finishAttempt(sceneId, params.origin),
        });
      }
      Alert.alert(
        'Source not loading',
        hasNextHoster
          ? 'This server may be blocked in your region or by your network/ISP. The site has another server you can try.'
          : 'This source may be blocked in your region or by your network/ISP. ' +
              'It usually works on other connections. Try another source on the scene, or a VPN.',
        hasNextHoster
          ? [{ text: 'Stay' }, { text: 'Next server', onPress: () => goNextHoster('slow') }]
          : [{ text: 'OK' }],
      );
    }, 25000);
    return () => clearTimeout(t);
  }, [extractedUrl, pagePlaying, httpDead, geoHintShown, waitsForUser, resolveStatus, inPage, params.origin, sendTerminal, sceneId, hasNextHoster, goNextHoster]);

  // Stage 0.8: mobile-side hoster resolvery. Mobile IP usera unika Cloudflare
  // Turnstile / CAPTCHA gate który blokuje Hetzner VPS, embed page renderuje
  // pełny HTML z player config, z którego liczymy direct m3u8/mp4 URL.
  //   - DoodStream-variant (playmogo/dood*), pass_md5 protokół (doodstream.ts)
  //   - P.A.C.K.E.R.-JWPlayer (luluvid/streamwish), eval-unpack (packerHoster.ts)
  //   - filemoon "Byse" SPA, JSON API + AES-256-GCM (filemoonHoster.ts)
  //   - mydaddy/flyflv (hqporner, pornoflix), `<source>` w embedzie (mydaddyEmbed.ts)
  //   - mixdrop, P.A.C.K.E.R. z MDCore.wurl (mixdropHoster.ts)
  // Sukces → NativeVideoPlayer (bez reklam/cookie). Fail → fallback do WebView.
  React.useEffect(() => {
    if (resolveAttempted || skipResolve || noExtract) return;
    (async () => {
      const source = refererHost ? `https://${refererHost.replace(/^https?:\/\//, '')}/` : undefined;
      const { isDoodStream, resolveDoodStream } = await import('../../lib/doodstream');
      const { isPackerHoster, resolvePackerHoster } = await import('../../lib/packerHoster');
      const { isFilemoonHoster, resolveFilemoonHoster } = await import('../../lib/filemoonHoster');
      const { isMixdropHoster, resolveMixdropHoster } = await import('../../lib/mixdropHoster');
      const { isVoeUrl, resolveVoePage } = await import('../../lib/voeResolver');
      const { MYDADDY_EMBED_RE, resolveMydaddyEmbed } = await import('../../lib/mydaddyEmbed');

      let result: { url?: string; headers?: Record<string, string>; error?: string } | null = null;
      if (isDoodStream(url)) {
        setResolveStatus('pending');
        result = await resolveDoodStream(url, source);
      } else if (isPackerHoster(url)) {
        setResolveStatus('pending');
        result = await resolvePackerHoster(url, source);
      } else if (isFilemoonHoster(url)) {
        setResolveStatus('pending');
        result = await resolveFilemoonHoster(url, source);
      } else if (isMixdropHoster(url)) {
        setResolveStatus('pending');
        result = await resolveMixdropHoster(url, source);
      } else if (isVoeUrl(url)) {
        // voe.sx (supjav i inne): resolwujemy NA TELEFONIE do direct m3u8 (token bound
        // do /16 telefonu → gra direct, zero WebView/proxy). Pusto → WebView fallback.
        setResolveStatus('pending');
        const voeLinks = await resolveVoePage(url);
        const best = voeLinks[0];
        // Pusty wynik musi trafic do galezi bledu ponizej, inaczej spinner zostaje na zawsze.
        result = best
          ? { url: best.direct_url || best.stream_url || undefined, headers: best.headers ?? undefined }
          : { error: 'voe: no links' };
      } else if (MYDADDY_EMBED_RE.test(url)) {
        // Embed bez Referera strony z playerem jest pusty; bez refererHost zakladamy hqporner.
        setResolveStatus('pending');
        const best = (await resolveMydaddyEmbed(url, source || 'https://hqporner.com/'))[0];
        result = best
          ? { url: best.direct_url || best.stream_url || undefined, headers: best.headers ?? undefined }
          : { error: 'mydaddy: no sources' };
      }

      setResolveAttempted(true);
      if (!result) {
        return; // nie nasz hoster, WebView fallback (INJECTED_JS) zajmie się resztą
      }
      // Resolver nie znalazl filmu, a strona ma inne hostery: od razu nastepny, bez strony tego
      // w WebView. Z 30 takich bledow voe w 3 tygodnie do 1.12.2026 zaden nie zagral potem w
      // WebView (404 na voe albo voe.sx zablokowany w sieci).
      // Mixdrop z zapasem przez proxy zostaje przy proxy (nizej), to pewniejsze niz inny hoster.
      if (!result.url && !params.fallbackProxyUrl && goNextHoster(result.error === 'video_deleted' ? 'gone' : 'resolver', result.error)) return;
      if (result.url) {
        setResolveStatus('idle');
        replacedRef.current = true;
        nav.replace('Player', {
          url: result.url,
          sceneId,
          origin: params.origin,
          title: params.title,
          playbackId: params.playbackId,
          entityKind,
          durationSec,
          refererHost,
          headers: result.headers,
          mode: 'video',
          via: 'hoster',
          // Zapas z backendu (mixdrop: adres przez proxy), PlayerScreen probuje go przed WebView.
          fallbackProxyUrl: params.fallbackProxyUrl,
          // Gdy ExoPlayer odrzuci adres, wracamy do tej strony zamiast "Playback failed",
          // po ktorym user oznaczal dzialajace zrodlo jako zepsute (przeglad kodu 2.11.2026).
          fallbackEmbedUrl: url,
          noExtract: true,
          altEmbedUrls,
        });
      } else {
        // Cichy resolver padl. Zamiast slepego zaulka z przyciskiem wchodzimy OD RAZU do
        // WebView, bo to jedyne miejsce, gdzie user moze przejsc wyzwanie. Powod zmiany:
        // playmogo i klony DoodStreama przeszly z NIEWIDZIALNEGO Turnstile na RENDEROWANY
        // (`turnstile.render`, zero znacznikow trybu invisible; sprawdzone 2026-08-22 przez
        // residential IP, gdzie strona ma 59 kB i pass_md5, wiec sam protokol zyje). Zadne
        // ciche pobranie tego nie przejdzie, wiec ekran bledu byl juz tylko dodatkowym
        // klikiem na drodze do dzialajacego odtwarzania (zgloszenia 57d6265a i 3d3e1b33:
        // "wszedzie doodstream resolver fail").
        // Skasowany albo uciety plik: WebView pokazywal tylko reklamy (z wyskakujacym
        // „You have 2 voice messages") i martwy player (zgloszenie 2ac73005, 14.11.2026).
        const isGone = result.error === 'video_deleted';
        if (isGone) setGone(true);
        setResolveStatus('idle');
        setSkipResolve(true);
        // Bez tego nie bylo wiadomo, czemu cichy resolver pada: ekran od razu przechodzi
        // do WebView i blad znikal. myvidplay/playmogo przez miesiac szly do WebView, bo
        // resolver bral ukryty szablon „Not Found" za usuniety film (2026-10-02).
        // error_kind 'resolver' nie wchodzi do oceny zrodel w source_stats, bo WebView moze ten
        // film jeszcze odtworzyc; ranking linkow (app/playback_rank.py) liczy go jako porazke,
        // bo prawie nigdy sie to nie udaje. Skasowany plik to koniec proby: 'gone'.
        if (params.origin) {
          let host = '';
          try {
            host = new URL(url).hostname;
          } catch {
            host = '';
          }
          const ev = {
            origin: params.origin,
            status: 'error' as const,
            scene_id: sceneId,
            error_kind: isGone ? 'gone' : 'resolver',
            error_detail: `${host}: ${result.error || 'unknown'}`.slice(0, 512),
            ...(isGone ? finishAttempt(sceneId, params.origin) : {}),
          };
          // Skasowany plik konczy probe; zwykla porazka resolvera nie, bo dalej jest strona.
          if (isGone) sendTerminal(ev);
          else client.reportPlaybackEvent(ev);
        }
        if (isGone) return;
        // Mixdrop w WebView to czarny ekran, wiec zamiast niego adres przez proxy.
        if (params.fallbackProxyUrl) {
          replacedRef.current = true;
          nav.replace('Player', {
            url: params.fallbackProxyUrl,
            sceneId,
            origin: params.origin,
            title: params.title,
            playbackId: params.playbackId,
            entityKind,
            durationSec,
            refererHost,
            mode: 'video',
            via: 'proxy',
            fallbackEmbedUrl: url,
            noExtract: true,
          });
        }
      }
    })();
  }, [url, refererHost, sceneId, durationSec, resolveAttempted, skipResolve, noExtract, nav]);

  // Cloudflare Turnstile porownuje deklarowany User-Agent z REALNYM srodowiskiem JS.
  // My podstawiamy WebView desktopowy UA Chrome na Windows, a pod spodem jest Android
  // WebView, wiec dla hosterow z tym zabezpieczeniem weryfikacja wychodzi negatywnie
  // (zgloszenie: "wywolanie cloudflare dziala, ale weryfikacja jest negatywna").
  // Dla nich NIE nadpisujemy UA, tylko zostawiamy wlasny UA WebView, ktory zgadza sie
  // ze srodowiskiem. Reszta hosterow dostaje desktopowy UA jak dotad, bo czesc z nich
  // serwuje mobilnym przegladarkom okrojona strone bez playera.
  const webViewUa = React.useMemo<string | undefined>(() => {
    try {
      const host = new URL(url).hostname.toLowerCase();
      if (/v[i1]k[i1]ngf[i1]le\.|playmogo\.|dood|d0000d|dooood|ds2play|doply/.test(host)) {
        return undefined;
      }
    } catch {
      // zly URL, zostaw domyslny
    }
    return DESKTOP_UA;
  }, [url]);

  const sourceHeaders = React.useMemo<Record<string, string>>(() => {
    const h: Record<string, string> = {};
    if (refererHost) {
      h['Referer'] = refererHost.startsWith('http') ? refererHost : `https://${refererHost}/`;
    }
    return h;
  }, [refererHost]);

  // WebView blokuje cross-origin nav, initialHostRef trzyma host pierwszego URL,
  // używany do allow-listy redirectów same-eTLD+1. DECLARED HERE (przed useEffectami
  // które go używają) żeby uniknąć ref-before-decl errors w lint.
  const initialHostRef = React.useRef<string | null>(null);
  // Czy WebView skonczyl ladowac JAKAKOLWIEK strone. Do tego momentu kazda nawigacja
  // top-frame to lancuch przekierowan serwera z pierwszego adresu (myvidplay.com 301 ->
  // playmogo.com), nie popunder: popunder potrzebuje zaladowanej strony z JS. Blokada
  // cross-domain przed pierwszym zaladowaniem zostawiala pusty ekran na kazdym
  // hosterze, ktory zmienil domene (zgloszenie 1278eb49, freeomovie/myvidplay).
  const webFirstLoadDoneRef = React.useRef(false);
  React.useEffect(() => {
    webFirstLoadDoneRef.current = false;
    try {
      initialHostRef.current = new URL(url).hostname;
    } catch {
      initialHostRef.current = null;
    }
  }, [url]);

  // Filter ad / preroll / midroll URLs, player JS hostów (xhamster, KVS, etc.)
  // czasem fetcha ad video PRZED rzeczywistym contentem. INJECTED_JS reportuje
  // każdy mp4/m3u8, bierzemy pierwszy NIE-ad URL.
  const isLikelyAd = React.useCallback((u: string): boolean => {
    const low = u.toLowerCase();
    if (/\/(preroll|midroll|postroll|adroll|ad-?\d+|advert)/.test(low)) return true;
    if (/(tsyndicate|sacdnssedge|exoclick|trafficstars|adskeeper|popmyads|magsrv|adcash)\./.test(low)) return true;
    // Trailer / preview thumbnails, często `_preview.mp4` lub thumb `.jpg.mp4`
    if (/_preview\.(mp4|m3u8)/.test(low)) return true;
    if (/\.jpg\.mp4/.test(low)) return true;
    return false;
  }, []);

  const onMessage = React.useCallback((evt: WebViewMessageEvent) => {
    try {
      const data = JSON.parse(evt.nativeEvent.data);
      if (inPage && data.type === 'page_playing') {
        if (!pagePlayingRef.current) {
          pagePlayingRef.current = true;
          setPagePlaying(true);
          if (params.origin) {
            // Strona zagrala tam, gdzie ExoPlayer nie dal rady: nastepnym razem od razu tu.
            // Nie przedluzamy przy wejsciu prosto do strony, zeby po 7 dniach wrocic do proby
            // natywnej.
            if (params.via !== 'page') rememberPageMode(params.origin).catch(() => {});
            sendTerminal({
              origin: params.origin,
              status: 'success',
              scene_id: sceneId,
              via: 'page',
              ...finishAttempt(sceneId, params.origin),
            });
          }
        }
        return;
      }
      // Poza trybem strony: film gra w WebView (PAGE_PLAYING_JS). Zapamietujemy chwile, sukces
      // idzie przy wyjsciu, chyba ze strona odda jeszcze adres do natywnego odtwarzacza.
      if (data.type === 'page_playing') {
        if (!pagePlayingRef.current) {
          pagePlayingRef.current = true;
          pagePlayMsRef.current = peekAttemptMs(sceneId, params.origin);
          setPagePlaying(true);
        }
        return;
      }
      if (data.type === 'video_url' && typeof data.url === 'string') {
        // W trybie "w stronie" niczego nie przenosimy do ExoPlayera.
        if (inPage) return;
        if (isLikelyAd(data.url)) return;
        if (noExtract) {
          // Strona doszla do pliku wideo, wiec monit "Source not loading" nie jest potrzebny.
          // Sukcesu stad nie liczymy: zglasza go dopiero film, ktory naprawde gra (page_playing).
          setPagePlaying(true);
          return;
        }
        setExtractedUrl((curr) => curr ?? data.url);
      }
      // Strona zglasza, ze czeka na klikniecie (widget zabezpieczenia sie wyrenderowal).
      // Zdejmujemy zaslone OD RAZU zamiast po 15 sekundach, inaczej user gapi sie w
      // spinner, a potem i tak musi kliknac. Zgloszenie: "galaxyporn czarny ekran po
      // Loading video".
      if (data.type === 'needs_interaction') {
        setRevealEmbed(true);
        setWaitsForUser(true);
      }
    } catch {
      // not JSON
    }
  }, [isLikelyAd, inPage, noExtract, params.origin, sendTerminal, sceneId]);

  // Gdy INJECTED_JS wyłapał czysty video URL z DOM/XHR, przerzucamy na
  // NativeVideoPlayer (expo-video / ExoPlayer) BEZ reklam, cookie consent,
  // related videos. Bez tego user widział tylko stronę hostera w WebView.
  React.useEffect(() => {
    if (!extractedUrl) return;
    replacedRef.current = true;
    nav.replace('Player', {
      url: extractedUrl,
      sceneId,
      origin: params.origin,
      title: params.title,
      playbackId: params.playbackId,
      entityKind,
      durationSec,
      refererHost: refererHost || (initialHostRef.current || undefined),
      mode: 'video',
      via: webViewVia,
      // Jak przy resolverze hostera: po odrzuceniu adresu wracamy do strony, juz bez wyciagania.
      fallbackEmbedUrl: url,
      noExtract: true,
      altEmbedUrls,
    });
  }, [extractedUrl, nav, url, sceneId, durationSec, refererHost, params.origin, params.title, params.playbackId, entityKind, webViewVia, altEmbedUrls]);

  React.useEffect(() => {
    upsertWatchProgress({ position_sec: 0, duration_sec: durationSec ?? undefined }).catch(
      () => {},
    );
  }, [upsertWatchProgress, durationSec]);

  // WebView blokuje cross-origin nav (popunder ad opens new tab/page poza embeddem).
  // Pierwsze ładowanie (`url`) ma `navigationType=undefined` lub `other`, przepuszczamy.
  // Cokolwiek innego (klik, JS redirect) z innego origin → block i log.
  // Ta sama lista co w doodstream.ts DOOD_HOSTS, tu jako regex po hoscie (bez importu
  // modulu ladowanego dynamicznie w resolverze).
  const isDoodHost = (h: string) =>
    /v[i1]k[i1]ngf[i1]le\.|playmogo\.|dood|d0000d|dooood|do0od|do7go|ds2play|doply\.|myvidplay\./i.test(h);

  // initialHostRef już declared wyżej (przed useEffect który robi nav.replace).
  const onShouldStartLoad = React.useCallback(
    (req: { url: string; navigationType?: string; isTopFrame?: boolean }) => {
      // Pierwsze załadowanie strony, przepuść.
      if (req.url === url) return true;
      // Subframes (iframe player), przepuść BIASES wyjątek dla ad-network domen.
      // Player JS rzuca XHR-y + sub-iframe-y do CDN-ów media; ad-network subframe loads
      // (mavrtracktor/exoclick/itp.) blokujemy żeby popundery nie wstrzyknęły się.
      if (req.isTopFrame === false) {
        try {
          const host = new URL(req.url).hostname.toLowerCase();
          for (let i = 0; i < AD_HOSTS.length; i++) {
            if (host === AD_HOSTS[i] || host.endsWith('.' + AD_HOSTS[i])) return false;
          }
        } catch {
          // ignore
        }
        return true;
      }
      // Przed pierwszym zaladowaniem strony to jeszcze przekierowania serwera z
      // pierwszego adresu (patrz webFirstLoadDoneRef), przepusc.
      if (!webFirstLoadDoneRef.current) return true;
      // Top-frame nav: pozwól na same-eTLD+1 (paradisehill.cc → en.paradisehill.cc,
      // pervl3.io → pervl5.io); blokuj cross-domain nav (adware popundery).
      try {
        const target = new URL(req.url).hostname.toLowerCase();
        const initial = initialHostRef.current?.toLowerCase();
        if (initial && target === initial) return true;
        // Rodzina DoodStreama (myvidplay/doply -> playmogo) to jeden hoster pod kilkoma
        // domenami; przeskok miedzy nimi po zaladowaniu (np. po Turnstile) tez jest legalny.
        if (initial && isDoodHost(target) && isDoodHost(initial)) return true;
        if (initial) {
          const tParts = target.split('.');
          const iParts = initial.split('.');
          if (tParts.length >= 2 && iParts.length >= 2 &&
              tParts.slice(-2).join('.') === iParts.slice(-2).join('.')) {
            return true;
          }
        }
      } catch {
        // ignore
      }
      return false;
    },
    [url],
  );

  // Etap do zdarzenia przy wyjsciu (ref, bo cleanup widzi tylko pierwszy render).
  stageRef.current = {
    reveal: revealEmbed,
    waits: waitsForUser,
    hint: geoHintShown,
    resolving: resolveStatus === 'pending',
  };
  // Wyjscie bez zadnego wyniku: film gral w stronie (sukces), strona nie oddala filmu mimo
  // monitu po 25 s (blad), albo user wyszedl wczesniej (abandoned z etapem). Podmiana na
  // natywny Player nie konczy proby, wynik zglosi tamten ekran.
  React.useEffect(
    () => () => {
      if (terminalSentRef.current || replacedRef.current || !params.origin) return;
      terminalSentRef.current = true;
      const s = stageRef.current;
      const http = lastHttpRef.current ? `http ${lastHttpRef.current}` : undefined;
      if (pagePlayingRef.current) {
        finishAttempt(sceneId, params.origin);
        client.reportPlaybackEvent({
          origin: params.origin,
          status: 'success',
          scene_id: sceneId,
          via: webViewVia,
          total_ms: pagePlayMsRef.current,
        });
        return;
      }
      client.reportPlaybackEvent({
        origin: params.origin,
        status: s.hint ? 'error' : 'abandoned',
        scene_id: sceneId,
        error_kind: s.hint ? 'webview_no_url' : s.resolving ? 'resolving' : s.waits ? 'captcha' : s.reveal ? 'page' : 'veil',
        error_detail: http,
        via: webViewVia,
        ...finishAttempt(sceneId, params.origin),
      });
    },
    // Jeden cleanup na ekran, wartosci z refow.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  if (gone) {
    return (
      <View style={[styles.root, styles.overlay]}>
        <Text style={styles.errorTitle}>Video removed</Text>
        <Text style={styles.errorBody}>The host removed this video or its file is broken. Try another source.</Text>
        <Pressable onPress={() => nav.goBack()} style={styles.btn} accessibilityRole="button">
          <Text style={styles.btnText}>Back</Text>
        </Pressable>
      </View>
    );
  }

  // DoodStream resolver in-flight, pokaż spinner zamiast WebView
  if (resolveStatus === 'pending') {
    return (
      <View style={[styles.root, styles.overlay]}>
        <ActivityIndicator color={theme.fg} size="large" />
        <Text style={styles.overlayText}>Resolving direct link...</Text>
      </View>
    );
  }

  return (
    <View style={styles.root}>
      <WebView
        source={{ uri: url, headers: sourceHeaders }}
        style={styles.video}
        userAgent={webViewUa}
        injectedJavaScriptBeforeContentLoaded={inPage ? IN_PAGE_JS + INJECTED_JS : PAGE_PLAYING_JS + INJECTED_JS}
        injectedJavaScript={DOOD_OVERLAY_JS}
        onMessage={onMessage}
        onShouldStartLoadWithRequest={onShouldStartLoad}
        onLoadEnd={() => {
          webFirstLoadDoneRef.current = true;
        }}
        onHttpError={onHttpError}
        onError={onLoadError}
        setSupportMultipleWindows={false}
        allowsInlineMediaPlayback
        mediaPlaybackRequiresUserAction={false}
        javaScriptEnabled
        domStorageEnabled
        thirdPartyCookiesEnabled
        mixedContentMode="always"
        allowsFullscreenVideo
        startInLoadingState
        renderLoading={() => (
          <View style={styles.overlay} pointerEvents="none">
            <ActivityIndicator color={theme.fg} size="large" />
            <Text style={styles.overlayText}>Loading hoster…</Text>
          </View>
        )}
      />
      {!extractedUrl && !revealEmbed && !httpDead && (
        <View style={styles.coverOverlay}>
          <ActivityIndicator color={theme.fg} size="large" />
          <Text style={styles.overlayText}>Loading video…</Text>
        </View>
      )}
      {httpDead && (
        <View style={[styles.coverOverlay, styles.overlay]}>
          <Text style={styles.errorTitle}>Source no longer available</Text>
          <Text style={styles.errorBody}>
            The host returned {httpDead}, this video was removed.
          </Text>
          <View style={styles.errorBtnRow}>
            {canMark && (
              <Pressable style={[styles.btn, styles.btnDanger]} onPress={markBroken} disabled={markBusy}>
                <Text style={styles.btnText}>{markBusy ? 'Marking…' : 'Mark broken'}</Text>
              </Pressable>
            )}
            <Pressable style={styles.btn} onPress={() => setHttpDead(null)}>
              <Text style={styles.btnText}>Try anyway</Text>
            </Pressable>
            <Pressable style={styles.btn} onPress={() => nav.goBack()}>
              <Text style={styles.btnText}>Back</Text>
            </Pressable>
          </View>
        </View>
      )}
      {extractedUrl && (
        <Pressable
          style={styles.extractBanner}
          onPress={() => {
            replacedRef.current = true;
            nav.replace('Player', {
              url: extractedUrl,
              sceneId,
              origin: params.origin,
              title: params.title,
              playbackId: params.playbackId,
              entityKind,
              durationSec,
              refererHost,
              mode: 'video',
              via: webViewVia,
              fallbackEmbedUrl: url,
              noExtract: true,
              altEmbedUrls,
            });
          }}
        >
          <Text style={styles.extractText}>▶ Open in native player</Text>
          <Text style={styles.extractSub}>{extractedUrl.slice(0, 80)}</Text>
        </Pressable>
      )}
    </View>
  );
}
