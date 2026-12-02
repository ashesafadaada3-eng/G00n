import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQueryClient } from '@tanstack/react-query';
import type { BufferOptions } from 'expo-video';
import React from 'react';
import { useClient } from '../../ClientContext';
import type { RootStackParamList } from '../../navigation';
import type { VideoBuffer } from '../../storage';

export interface RouteParams {
  /** Lista jakości tego samego wideo → przełącznik w playerze (user-request 89845707). */
  qualityLinks?: { label: string; url: string; headers?: Record<string, string>; proxyUrl?: string }[];
  url: string;
  sceneId: string;
  // 'tube:<sitetag>' źródła, do telemetrii odtwarzania (ranking źródeł). Opcjonalne;
  // brak → telemetria pomijana (np. canonical/paradisehill bez tube-origin).
  origin?: string;
  // Post/scene page URL dla tubów IP-bound resolwowanych phone-side (sxyprn/eporner/
  // fpoxxx). Gdy native player padnie na initial-load (token bound do innego IP /
  // wygasł), Player RE-RESOLVUJE świeżo z tej strony (nowy token, bieżący IP) zamiast
  // retry martwego URL-a. Zero VPS bandwidth. Ustawiane przez SceneDetail.openAsVideo.
  resolvePageUrl?: string;
  // 'scene' (default, back-compat z istniejącymi nav callami) lub 'movie'.
  // Player dispatcheruje upsertProgress vs upsertMovieProgress. Wcześniej
  // MovieDetail przekazywał movieId jako sceneId, backend /scenes/<movieId>/
  // progress zwracał 404 (silently caught). Po dodaniu /movies/{id}/progress
  // (2026-05-28) mamy proper routing.
  entityKind?: 'scene' | 'movie';
  // playback_source.id, gdy podane, ekran błędu (native 404/410 lub WebView
  // onHttpError) pokazuje „Mark broken” który oznacza źródło dead i wraca.
  playbackId?: string;
  durationSec?: number | null;
  refererHost?: string;
  title?: string;
  mode?: 'video' | 'webview';
  headers?: Record<string, string>;
  fallbackProxyUrl?: string;
  fallbackEmbedUrl?: string;
  // Skad przyszedl adres, do telemetrii (patrz RootStackParamList.Player.via).
  via?: string;
  // Graj w stronie, bez wyciagania adresu do ExoPlayera (lib/pageMode.ts).
  inPage?: boolean;
  // WebView bez cichego resolvera i bez wyciagania adresu (patrz RootStackParamList.Player).
  noExtract?: boolean;
  // Pozostale hostery tej samej strony, po kolei (patrz RootStackParamList.Player).
  altEmbedUrls?: string[];
}

// Wspólny helper dla native + WebView ekranu błędu: oznacza playback source jako
// dead (scene lub movie) i wraca do detalu. Bug a78cc3b6: gdy hoster zwraca 404
// przy odtwarzaniu (sxyprn .vid CDN gone, fpo video usunięte), user nie miał jak
// tego zidentyfikować/zgłosić z Playera, tylko „Back”. Teraz: jeden tap → dead.
export function useMarkSourceBroken(params: RouteParams) {
  const client = useClient();
  const queryClient = useQueryClient();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Player'>>();
  const [busy, setBusy] = React.useState(false);
  const canMark = !!params.playbackId;
  const markBroken = React.useCallback(async () => {
    if (!params.playbackId) {
      nav.goBack();
      return;
    }
    setBusy(true);
    try {
      if (params.entityKind === 'movie') {
        await client.markMoviePlaybackDead(params.sceneId, params.playbackId);
        queryClient.invalidateQueries({ queryKey: ['movie', params.sceneId] });
      } else {
        await client.markPlaybackDead(params.sceneId, params.playbackId);
        queryClient.invalidateQueries({ queryKey: ['scene', params.sceneId] });
      }
      // refetchType:'none', oznacz stale bez wymuszania refetcha całej infinite-listy
      // (po powrocie do Scenes powodowało przeładowanie wszystkich stron = obciążenie,
      // bug-report 5df48551). Lista odświeży się przy pull-to-refresh / zmianie filtra.
      queryClient.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
    } catch {
      // best-effort, i tak wracamy; źródło zostanie do następnej próby
    } finally {
      setBusy(false);
      nav.goBack();
    }
  }, [client, queryClient, nav, params.playbackId, params.entityKind, params.sceneId]);
  return { markBroken, canMark, busy };
}

// Operator albo kraj blokuje serwis (zgloszenie 3eaaaed7, 2026-10-23): polaczenie z CDN jest
// zrywane ("SocketException: Connection reset", w handshake TLS "Connection reset by peer").
// W 14 dni 2,5% urzadzen, glownie xvideos, xnxx i xhamster. Zrodlo dziala, wiec bez "Mark
// broken"; pomaga VPN albo inne zrodlo.
export function isBlockedNetworkError(msg: string | undefined | null): boolean {
  return !!msg && /Connection reset|ECONNRESET/i.test(msg);
}

// Czy komunikat błędu ExoPlayera wskazuje na trwale usunięte źródło (404/410)?
// 403 NIE liczy się (auth/IP-bound → fallback proxy/WebView może uratować).
export function isGoneError(msg: string | undefined | null): boolean {
  if (!msg) return false;
  // Blad certyfikatu to nie usuniety film. "Trust anchor for certification path not found"
  // lapal sie na "not found", wiec 93 odtworzenia eporner w tydzien (CDN z GlobalSign R6,
  // ktorego starsze Androidy nie znaja) szly jako "gone": zly komunikat i zla telemetria.
  if (/SSLHandshake|CertPathValidator|Trust anchor|certificate/i.test(msg)) return false;
  return /\b(404|410)\b|response code:\s*4(0[14])|not found|gone/i.test(msg);
}

/**
 * Opcje bufora ExoPlayera dla poziomu z ustawien (null = domyslne expo-video, 25 s do przodu).
 * Rzadzi limit w bajtach, jak demuxer-max-bytes w mpv: bufor ExoPlayera siedzi na stercie
 * Javy, wiec limit w czasie przy 4K zjadlby za duzo pamieci, a przy 480p dalby malo.
 * 48 MB to ok. 1,5 min przy 1080p (3,5 min przy 720p z hqporner), 72 MB ok. 2,5 min.
 * Sterta na emulatorze 2026-11-02: Standard 37 MB, 48 MB bufora 87 MB, 96 MB az 138 MB.
 * Czesc telefonow ma limit sterty 128 MB, stad Max tylko 72 MB.
 *
 * Pulapka expo-video 2.0.6 (VideoPlayerLoadControl.applyBufferOptions): `minBufferForPlayback`
 * w sekundach trafia do bufferForPlaybackMs BEZ mnozenia przez 1000, chyba ze po przemnozeniu
 * jest wiekszy od `targetBufferMs`; wtedy bierze `targetBufferMs`. A ten getter zawsze oddaje
 * domyslne 25 000 ms (stala expo-video), bo setter nie zapisuje pola. Pierwsza wersja
 * (minBufferForPlayback 1000) kazala wiec czekac na 25 s wideo przed startem i po kazdym
 * skoku: start wolniejszy o ok. 30% u ludzi (2.11.2026). Prog jest wiec albo do 25 ms, albo
 * 25 s, nic pomiedzy (domyslny bez opcji: 2 s). Dlatego:
 * - opcje ustawia PlayerScreen dopiero po pierwszym readyToPlay (start jak Standard);
 * - minBufferForPlayback 25, najwiecej, ile przechodzi galezia bez mnozenia: 25 ms danych
 *   przed wznowieniem po skoku i po zacieciu.
 * Poprawka w natywnym kodzie wymaga nowego APK (patch expo-video). Po podniesieniu
 * expo-video sprawdz, czy to poprawili.
 */
export function videoBufferOptions(level: VideoBuffer): BufferOptions | null {
  if (level === 'standard') return null;
  return {
    preferredForwardBufferDuration: 1000,
    minBufferForPlayback: 25,
    maxBufferBytes: (level === 'max' ? 72 : 48) * 1024 * 1024,
    prioritizeTimeOverSizeThreshold: false,
  };
}
