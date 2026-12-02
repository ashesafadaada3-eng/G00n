/**
 * Pionowy pager klipow z DWOMA playerami (aktywny + nastepny w buforze).
 *
 * Wydzielone ze SwipeScreen (2026-09-16), bo strona tworcy pokazuje te same klipy w ten
 * sam sposob. Komponent odpowiada tylko za odtwarzanie i przewracanie stron; feed,
 * telemetria, autoSwipe i dolny pasek zostaly w ekranach, ktore go uzywaja.
 */
import { createVideoPlayer, type VideoPlayer } from 'expo-video';
import React from 'react';
import { AppState, StyleSheet, View } from 'react-native';
import PagerView from 'react-native-pager-view';

import type { ClipFeedItem } from '../../types';
import { ClipCell } from './ClipCell';
import { ClipsUnreachableCard, UNREACHABLE_AFTER, clipUnreachable } from './ClipsUnreachable';

/** Co dzialo sie na stronie, z ktorej wlasnie zeszlismy (do telemetrii). */
export interface ClipLeaveInfo {
  dwellMs: number;
  loops: number;
  positionSec: number;
}

interface Props {
  items: ClipFeedItem[];
  index: number;
  initialPage?: number;
  onPageSelected: (next: number) => void;
  /** Zejscie ze strony `prevIndex`; wolane po zmianie `index`, nie przy odmontowaniu. */
  onLeave?: (prevIndex: number, info: ClipLeaveInfo) => void;
  soundOn: boolean;
  onToggleSound: () => void;
  isLiked: (item: ClipFeedItem) => boolean;
  onLike: (item: ClipFeedItem, position: number) => void;
  onNotInterested: (item: ClipFeedItem, position: number) => void;
  onCreatorPress?: (creator: string) => void;
  /** Ref pagera dla wywolujacego (autoSwipe robi `setPage`). */
  pagerRef?: React.MutableRefObject<any>;
  /**
   * Klip na stronie `index` sie nie odtworzy. `reason` to komunikat odtwarzacza albo
   * 'stall' (po STALL_MS dalej bez obrazu). Przy bledzie wywolujacy przewija dalej, przy
   * 'stall' tylko zglasza: wolne lacze to nie zepsuty klip.
   */
  onError?: (index: number, reason: string) => void;
  /** Klip dogral do konca (przy zapetleniu: kazde przejscie przez koniec). */
  onClipEnd?: (index: number) => void;
  /**
   * Ekran pod spodem (Edge, gdy na wierzchu jest strona tworcy): playery sa zwolnione,
   * po powrocie powstaja od nowa i klip gra dalej od miejsca, w ktorym stanal.
   */
  suspended?: boolean;
}

/** Tyle czekamy na pierwszy obraz, zanim zglosimy klip jako stojacy. */
const STALL_MS = 12000;

/**
 * Tyle stron w kazda strone od biezacej ma komorke z plakatem; reszta to pusty widok.
 * Pager montuje wszystkie strony, a kazdy plakat 1080x1920 to ~8 MB pamieci natywnej:
 * strona tworcy z 60 klipami brala +475 MB, dlugi Edge rosl z kazda doladowana strona.
 */
const RENDER_WINDOW = 2;

/**
 * Zwolnione playery trzymamy jeszcze chwile (GOON-A1, 2026-10-23). Zdarzenie wyslane z
 * watku natywnego tuz przed `release()` (np. `timeUpdate`, u nas co 0,25 s) dochodzi do JS
 * pozniej, a gdy obiekt playera zdazyl zniknac w GC, expo-modules-core rzuca "Value is
 * undefined, expected an Object" i wywraca cala apke. Po samym `release()` nic juz nie
 * przychodzi (sprawdzone na emulatorze 2026-10-24), wiec wystarczy przetrzymac obiekty
 * przez czas, w ktorym zdarzenia sa w drodze. Zerowanie zegara zmniejsza ich liczbe.
 */
const recentlyReleased = new Set<VideoPlayer[]>();
const RELEASED_HOLD_MS = 5000;

function releasePlayers(ps: VideoPlayer[]) {
  for (const p of ps) {
    try {
      p.timeUpdateEventInterval = 0;
      p.release();
    } catch {
      // juz zwolniony
    }
  }
  recentlyReleased.add(ps);
  setTimeout(() => recentlyReleased.delete(ps), RELEASED_HOLD_MS);
}

/**
 * Plik klipu zniknal (twórca skasowal): ExoPlayer konczy sie kodem HTTP 403/404/410.
 * Tylko wtedy przewijamy sami. Bledy sieci i TLS (np. SSLHandshakeException na
 * emulatorze, blokada RedGifs w danym kraju) dotycza wszystkich klipow naraz, wiec
 * samo przewijanie przelecialoby przez caly feed w kilka sekund.
 */
export function clipGone(reason: string): boolean {
  return /response code: (403|404|410)\b/i.test(reason);
}

/** Po tylu zepsutych klipach z rzedu przestajemy przewijac: to raczej siec niz klipy. */
export const MAX_AUTO_SKIPS = 3;

/** Adres wideo klipu (HD, a gdy go nie ma, SD). Klip bez zadnego z nich sie nie odtworzy. */
export function clipSource(item: ClipFeedItem): string | null {
  return item.clip.hd_url || item.clip.sd_url || null;
}

export function ClipPager({
  items,
  index,
  initialPage = 0,
  onPageSelected,
  onLeave,
  soundOn,
  onToggleSound,
  isLiked,
  onLike,
  onNotInterested,
  onCreatorPress,
  pagerRef,
  onError,
  onClipEnd,
  suspended = false,
}: Props) {
  const localRef = React.useRef<any>(null);
  const ref = pagerRef ?? localRef;

  const players = React.useRef<VideoPlayer[]>([]);
  const loopsRef = React.useRef(0);
  const activatedAtRef = React.useRef(0);
  const [activePlayer, setActivePlayer] = React.useState<VideoPlayer | null>(null);
  // Strona, ktorej activePlayer faktycznie gra. `index` zmienia sie o render wczesniej niz
  // activePlayer, wiec bez tego nowa strona dostawala na chwile player POPRZEDNIEGO klipu:
  // jego obraz przeskakiwal na nowa strone i dopiero potem przychodzil wlasciwy (2026-10-21).
  const [activeIndex, setActiveIndex] = React.useState<number | null>(null);
  const loadedSrc = React.useRef<Map<VideoPlayer, string | null>>(new Map());
  // Komunikat bledu kazdego playera, takze tego w buforze. Klip, ktory padl jeszcze jako
  // nastepny, po przewinieciu zglaszal samo 'error' bez tresci (1.11: 115 takich z jednego
  // urzadzenia w pol godziny), wiec nie dalo sie odroznic skasowanego klipu od blokady.
  const errorMsg = React.useRef<Map<VideoPlayer, string>>(new Map());
  // Rozne klipy z bledem polaczenia od ostatniego, ktory sie odtworzyl.
  const netFails = React.useRef<Set<string>>(new Set());
  const [unreachable, setUnreachable] = React.useState(false);
  const [retryKey, setRetryKey] = React.useState(0);
  // Zwalniamy, nie pauzujemy (GOON-9X, 2026-10-23): ExoPlayer trzyma do 25 s wideo w
  // stercie Javy, ~25-30 MB na player. Edge pod strona tworcy trzymal swoje dwa, modal
  // tworcy dokladal dwa kolejne i Redmi z limitem 256 MB padal na OutOfMemoryError.
  // `replace(null)` nie wystarcza, bufor zostaje w puli alokatora do release().
  // Pozycja klipu przy zawieszeniu: nowy player po powrocie gra od tego miejsca, nie od
  // poczatku (pomysl z PR #1, 2026-10-21).
  const resumeRef = React.useRef<{ index: number; sec: number } | null>(null);
  React.useEffect(() => {
    // Tworzymy tylko na pierwszym planie (ExoPlayer w tle rzuca; wzor z PlayerScreen).
    if (suspended || AppState.currentState !== 'active') return;
    players.current = [createVideoPlayer(null), createVideoPlayer(null)];
    const subs = players.current.map((p) => {
      p.loop = true;
      p.timeUpdateEventInterval = 0.25;
      return p.addListener('statusChange', (e) => {
        if (e.status === 'error') errorMsg.current.set(p, e.error?.message || 'error');
      });
    });
    return () => {
      for (const s of subs) s.remove();
      const at = prevIndexRef.current;
      resumeRef.current = null;
      if (at !== null && players.current.length) {
        try {
          resumeRef.current = { index: at, sec: players.current[at % 2].currentTime || 0 };
        } catch {
          // juz zwolniony
        }
      }
      releasePlayers(players.current);
      players.current = [];
      loadedSrc.current.clear();
      errorMsg.current.clear();
      setActivePlayer(null);
    };
  }, [suspended]);

  const ensureSource = React.useCallback((p: VideoPlayer, src: string | null) => {
    if (loadedSrc.current.get(p) === src) return;
    loadedSrc.current.set(p, src);
    errorMsg.current.delete(p);
    try {
      p.replace(src ? { uri: src } : null);
    } catch {
      // brak zrodla / zwolniony player
    }
  }, []);

  // Aktywacja strony `index`: player i%2 gra, (i+1)%2 laduje nastepny.
  //
  // Zaleznosci to NUMER strony i adresy wideo, nie cala tablica `items` ani `soundOn`
  // (2026-09-16). Kazda zmiana tamtych rzeczy przewijala klip na poczatek: dociagniecie
  // kolejnej strony feedu podmienialo tablice w srodku ogladania („losowo miga i laduje
  // sie od nowa"), a wlaczenie dzwieku restartowalo wideo. Wyciszenie ma wlasny efekt
  // nizej, `items` czytamy przez ref.
  const prevIndexRef = React.useRef<number | null>(null);
  // Kiedy zawiesilismy ekran: czas na stronie tworcy nie liczy sie do dwell klipu.
  const suspendedAtRef = React.useRef<number | null>(null);
  const leaveRef = React.useRef(onLeave);
  leaveRef.current = onLeave;
  const itemsRef = React.useRef(items);
  itemsRef.current = items;
  const soundRef = React.useRef(soundOn);
  soundRef.current = soundOn;
  const errorRef = React.useRef(onError);
  errorRef.current = onError;
  const endRef = React.useRef(onClipEnd);
  endRef.current = onClipEnd;
  const activeSrc = items[index] ? clipSource(items[index]) : null;
  const nextSrc = items[index + 1] ? clipSource(items[index + 1]) : null;
  React.useEffect(() => {
    if (suspended) {
      if (suspendedAtRef.current === null) suspendedAtRef.current = Date.now();
      return;
    }
    const ps = players.current;
    const items = itemsRef.current;
    if (!ps.length || !items.length) return;
    const item = items[index];
    if (!item) return;
    const active = ps[index % 2];
    const standby = ps[(index + 1) % 2];

    const prev = prevIndexRef.current;
    if (prev !== null && prev !== index && items[prev]) {
      const prevPlayer = ps[prev % 2];
      let pos = 0;
      try {
        pos = prevPlayer.currentTime || 0;
      } catch {
        pos = 0;
      }
      leaveRef.current?.(prev, {
        dwellMs: Date.now() - activatedAtRef.current,
        loops: loopsRef.current,
        positionSec: pos,
      });
      try {
        prevPlayer.pause();
      } catch {
        // ignore
      }
    }
    const resumedAt = suspendedAtRef.current;
    suspendedAtRef.current = null;
    if (resumedAt !== null && prev === index) {
      // Powrot na ten sam klip: dwell liczy dalej bez czasu spedzonego gdzie indziej.
      activatedAtRef.current += Date.now() - resumedAt;
    } else {
      activatedAtRef.current = Date.now();
      loopsRef.current = 0;
    }
    prevIndexRef.current = index;

    const resume = resumeRef.current;
    resumeRef.current = null;
    const startSec = resumedAt !== null && prev === index && resume?.index === index ? resume.sec : 0;

    ensureSource(active, activeSrc);
    active.muted = !soundRef.current;
    active.playbackRate = 1.0;
    try {
      active.currentTime = startSec;
      // W tle nie startujemy (strona mogla sie zmienic, gdy apki nie widac); wznowi efekt
      // powrotu z tla nizej.
      if (AppState.currentState === 'active') active.play();
    } catch {
      // ignore
    }
    setActivePlayer(active);
    setActiveIndex(index);
    const sub = active.addListener('playToEnd', () => {
      loopsRef.current += 1;
      endRef.current?.(index);
    });
    // Czarny ekran (zgloszenie Jana 2026-10-02): skasowany klip daje 403 i na wideo, i na
    // plakacie, a nic tego nie zglaszalo. Klip mogl sie wywrocic jeszcze w buforze
    // (player standby), wtedy statusChange juz nie przyjdzie, stad sprawdzenie od razu.
    // Kazdy rodzaj raz na wejscie na strone; po 'stall' blad moze jeszcze przyjsc.
    const reported = new Set<string>();
    const report = (reason: string) => {
      const kind = reason === 'stall' ? 'stall' : 'error';
      if (reported.has(kind) || reported.has('error')) return;
      reported.add(kind);
      if (clipUnreachable(reason)) {
        netFails.current.add(item.clip.id);
        if (netFails.current.size >= UNREACHABLE_AFTER) setUnreachable(true);
      }
      errorRef.current?.(index, reason);
    };
    const played = () => {
      netFails.current.clear();
      setUnreachable(false);
    };
    const subStatus = active.addListener('statusChange', (e) => {
      if (e.status === 'error') report(e.error?.message || 'error');
      else if (e.status === 'readyToPlay') played();
    });
    if (active.status === 'error') report(errorMsg.current.get(active) || 'error');
    else if (active.status === 'readyToPlay') played();
    const stall = setTimeout(() => {
      if (active.status !== 'readyToPlay' && active.status !== 'error') report('stall');
    }, STALL_MS);

    if (nextSrc) {
      ensureSource(standby, nextSrc);
      try {
        standby.pause();
      } catch {
        // ignore
      }
    }
    // Bez wibracji przy przewinieciu (zgloszenie 12db400a: "bardzo meczace" przy
    // przewijaniu jednego klipu za drugim).
    return () => {
      sub.remove();
      subStatus.remove();
      clearTimeout(stall);
    };
  }, [index, activeSrc, nextSrc, ensureSource, suspended, retryKey]);

  // "Try again" na karcie: oba playery laduja swoje klipy od nowa.
  const retry = React.useCallback(() => {
    netFails.current.clear();
    setUnreachable(false);
    loadedSrc.current.clear();
    setRetryKey((k) => k + 1);
  }, []);

  // Zmiana dzwieku bez zmiany strony.
  React.useEffect(() => {
    if (activePlayer) activePlayer.muted = !soundOn;
  }, [soundOn, activePlayer]);

  // Powrot z tla (2026-10-26). expo-video sam pauzuje player, gdy apka schodzi w tlo
  // (VideoManager.onAppBackgrounded), ale po powrocie go nie wznawia, wiec po wyjsciu
  // przyciskiem home i powrocie z ostatnich aplikacji klip stal na jednej klatce az do
  // przewiniecia. Edge nie ma recznej pauzy, wiec aktywny klip na wierzchu zawsze gra.
  const [appActive, setAppActive] = React.useState(() => AppState.currentState === 'active');
  React.useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => setAppActive(s === 'active'));
    return () => sub.remove();
  }, []);
  React.useEffect(() => {
    if (!appActive || !activePlayer) return;
    try {
      activePlayer.play();
    } catch {
      // juz zwolniony
    }
  }, [appActive, activePlayer]);

  return (
    <View style={styles.pager}>
      <PagerView
        ref={ref}
        style={styles.pager}
        orientation="vertical"
        initialPage={initialPage}
        offscreenPageLimit={1}
        overdrag
        onPageSelected={(e: { nativeEvent: { position: number } }) => onPageSelected(e.nativeEvent.position)}
      >
        {items.map((it, i) => (
          <View key={it.clip.id} style={styles.page} collapsable={false}>
            {Math.abs(i - index) <= RENDER_WINDOW ? (
              <ClipCell
                item={it}
                active={i === index}
                // Przy zawieszeniu VideoView znika w tym samym commicie, zanim efekt zwolni playera.
                player={i === index && i === activeIndex && !suspended ? activePlayer : null}
                muted={!soundOn}
                liked={isLiked(it)}
                onToggleMute={onToggleSound}
                onLike={() => onLike(it, i)}
                onNotInterested={() => onNotInterested(it, i)}
                onCreatorPress={onCreatorPress}
              />
            ) : null}
          </View>
        ))}
      </PagerView>
      {unreachable && !suspended ? <ClipsUnreachableCard onRetry={retry} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  pager: { flex: 1 },
  page: { flex: 1 },
});
