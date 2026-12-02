/**
 * Podpowiedzi przy pierwszym uzyciu (2026-11-02, zamiast 7 slajdow samouczka na starcie).
 *
 * Slajdy opisywaly ekrany, ktorych user jeszcze nie widzial, wiec po minucie nic z nich nie
 * zostawalo. Tu kazda podpowiedz pokazuje sie raz, wtedy gdy user pierwszy raz trafia na
 * dany ekran, i obrysowuje prawdziwy element (kafelek, przycisk filtrow, gwiazdki serwisu).
 * Wzor z MyPGallery, ale bez ich bledu: tam samouczek lecial na pustym ekranie i polowa
 * krokow wskazywala elementy, ktorych jeszcze nie bylo. Tu podpowiedz czeka, az element
 * jest na ekranie.
 *
 * Uzycie na ekranie: `useTip('scenes-filter', ref)`, gdzie ref wskazuje View z
 * `collapsable={false}` (inaczej Android nie zmierzy). `null` zamiast refa = karta na srodku
 * bez obrysu (gesty odtwarzacza). Kolejnosc wedlug ORDER, jedna na raz, po "Got it"
 * nastepna z tego samego ekranu. Nic nie wyskakuje, gdy otwarte jest "What's new" albo
 * ankieta (popupBus). Ustawienia > "Show tips again" czysci liste pokazanych.
 */
import { useIsFocused } from '@react-navigation/native';
import React from 'react';
import {
  Animated,
  BackHandler,
  Dimensions,
  Pressable,
  StyleSheet,
  Text,
  View,
  useWindowDimensions,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { NEWEST_CHANGELOG_ID } from '../changelog';
import {
  getOnboardingSeen,
  getTipsSeen,
  setLastSeenChangelog,
  setOnboardingSeen,
  setTipsSeen,
} from '../storage';
import { fonts, theme } from '../theme';
import { anyPopupOpen, onPopupsChange } from './popupBus';

export type TipId = 'scenes-tile' | 'scenes-filter' | 'scenes-more' | 'sites' | 'edge-tags' | 'player';

// Tresc ma sie zgadzac z prawdziwymi gestami i menu (SceneActionsContext, SitesScreen
// openMenu, PlayerScreen gesty, SwipeScreen arkusz tagow).
const TIPS: Record<TipId, { title: string; body: string }> = {
  'scenes-tile': {
    title: 'Scenes',
    body: 'Tap a tile for details, or ▶ to start playing right away. Press and hold a tile to save it for later, hide it or merge duplicates.',
  },
  'scenes-filter': {
    title: 'Filters',
    body: 'Narrow the list by length, tags, studio or performer, or change the sort.',
  },
  'scenes-more': {
    title: 'More',
    body: 'Performers, Tags, Favorites and Watch later live here, plus Tile layout, where you pick columns and what shows on a tile.',
  },
  sites: {
    title: 'Sites',
    body: 'The stars show how fresh a site is and how well it plays, tap them for details. Press and hold a site to pin it to the top or hide it from your feed.',
  },
  'edge-tags': {
    title: 'Tune your feed',
    body: 'Pick tags you want more of. In the same sheet you can hide tags for good and hide AI-generated clips.',
  },
  player: {
    title: 'Player gestures',
    body: 'Tap to show or hide the controls. Double-tap left or right to skip. Swipe across the video to jump anywhere, or up and down on the right side for volume. Videos start muted, tap the speaker for sound.',
  },
};
const ORDER: TipId[] = ['scenes-tile', 'scenes-filter', 'scenes-more', 'sites', 'edge-tags', 'player'];

type Target = React.RefObject<View | null> | null;
type Rect = { x: number; y: number; w: number; h: number };

interface Ctx {
  request: (id: TipId, target: Target, delayMs: number) => () => void;
  reset: () => void;
}
const TipsCtx = React.createContext<Ctx | null>(null);

/** Zglasza podpowiedz, dopoki ekran ma fokus. Pokaze sie, jesli jeszcze jej nie bylo. */
export function useTip(
  id: TipId,
  target: Target,
  { enabled = true, delayMs = 900 }: { enabled?: boolean; delayMs?: number } = {},
) {
  const ctx = React.useContext(TipsCtx);
  const focused = useIsFocused();
  React.useEffect(() => {
    if (!ctx || !enabled || !focused) return;
    return ctx.request(id, target, delayMs);
  }, [ctx, id, target, enabled, focused, delayMs]);
}

/** Ustawienia: pokaz wszystkie podpowiedzi jeszcze raz. */
export function useResetTips(): () => void {
  return React.useContext(TipsCtx)?.reset ?? (() => {});
}

export function TipsProvider({ children }: { children: React.ReactNode }) {
  // null = jeszcze nie wczytane albo keystore nie dziala (wtedy podpowiedzi wcale).
  const [seen, setSeen] = React.useState<Set<string> | null>(null);
  const pending = React.useRef(new Map<TipId, { target: Target; at: number }>()).current;
  const [current, setCurrent] = React.useState<{ id: TipId; rect: Rect | null } | null>(null);
  const [tick, setTick] = React.useState(0);
  const bump = React.useCallback(() => setTick((t) => t + 1), []);
  // Odstep po zamknieciu karty, zeby nastepna nie wskoczyla w tej samej klatce.
  const calmUntil = React.useRef(0);

  React.useEffect(() => {
    let cancelled = false;
    (async () => {
      const ids = await getTipsSeen();
      if (!(await getOnboardingSeen())) {
        // Pierwsze uruchomienie: bez "What's new" ze zmianami sprzed instalacji. Ankieta
        // i "What's new" czekaja na te flage (dawniej ustawial ja koniec slajdow).
        await setOnboardingSeen(true);
        if (NEWEST_CHANGELOG_ID) setLastSeenChangelog(NEWEST_CHANGELOG_ID).catch(() => {});
      }
      if (!cancelled && ids) setSeen(new Set(ids));
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  React.useEffect(
    () =>
      onPopupsChange(() => {
        // Ankieta wyskakuje 0,7 s po zamknieciu "What's new"; dajemy jej pierwszenstwo.
        if (!anyPopupOpen()) calmUntil.current = Date.now() + 2500;
        bump();
      }),
    [bump],
  );

  const request = React.useCallback(
    (id: TipId, target: Target, delayMs: number) => {
      pending.set(id, { target, at: Date.now() + delayMs });
      bump();
      return () => {
        pending.delete(id);
        bump();
      };
    },
    [pending, bump],
  );

  React.useEffect(() => {
    if (current) {
      // Ekran stracil fokus (np. przejscie z kodu): karta znika, ale zostaje do pokazania.
      if (!pending.has(current.id)) setCurrent(null);
      return;
    }
    if (!seen || anyPopupOpen()) return;
    const next = ORDER.find((id) => pending.has(id) && !seen.has(id));
    if (!next) return;
    const entry = pending.get(next)!;
    let cancelled = false;
    let retry: ReturnType<typeof setTimeout> | null = null;
    const later = () => {
      retry = setTimeout(bump, 1500);
    };
    const timer = setTimeout(() => {
      if (cancelled || anyPopupOpen()) return;
      if (entry.target === null) {
        setCurrent({ id: next, rect: null });
        return;
      }
      const el = entry.target.current;
      if (!el) return later();
      // measure (pageX/pageY wzgledem korzenia RN), nie measureInWindow: ta na Androidzie
      // z rysowaniem pod paskiem stanu oddawala y przesuniete o pasek (emulator 2026-11-02).
      el.measure((_fx, _fy, w, h, x, y) => {
        if (cancelled) return;
        // Element musi byc na ekranie (lista jeszcze pusta albo przewinieta = sprobuj pozniej).
        const winH = Dimensions.get('window').height;
        if (w > 0 && h > 0 && y >= 0 && y + h / 2 < winH) setCurrent({ id: next, rect: { x, y, w, h } });
        else later();
      });
    }, Math.max(0, entry.at - Date.now(), calmUntil.current - Date.now()));
    return () => {
      cancelled = true;
      clearTimeout(timer);
      if (retry) clearTimeout(retry);
    };
  }, [tick, current, seen, pending, bump]);

  const markSeen = React.useCallback((ids: string[]) => {
    setSeen((prev) => {
      const nextSeen = new Set(prev ?? []);
      ids.forEach((i) => nextSeen.add(i));
      setTipsSeen([...nextSeen]).catch(() => {});
      return nextSeen;
    });
    calmUntil.current = Date.now() + 500;
    setCurrent(null);
  }, []);

  const reset = React.useCallback(() => {
    setTipsSeen([]).catch(() => {});
    setSeen(new Set());
  }, []);

  const ctx = React.useMemo(() => ({ request, reset }), [request, reset]);

  return (
    <TipsCtx.Provider value={ctx}>
      {children}
      {current ? (
        <TipOverlay
          key={current.id}
          tip={TIPS[current.id]}
          rect={current.rect}
          onGotIt={() => markSeen([current.id])}
          onSkip={() => markSeen(ORDER)}
        />
      ) : null}
    </TipsCtx.Provider>
  );
}

const PAD = 6;
const CARD_MAX_W = 420;

function TipOverlay({
  tip,
  rect,
  onGotIt,
  onSkip,
}: {
  tip: { title: string; body: string };
  rect: Rect | null;
  onGotIt: () => void;
  onSkip: () => void;
}) {
  const { width: W, height: H } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const fade = React.useRef(new Animated.Value(0)).current;
  const pulse = React.useRef(new Animated.Value(0)).current;

  React.useEffect(() => {
    Animated.timing(fade, { toValue: 1, duration: 200, useNativeDriver: true }).start();
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, { toValue: 1, duration: 900, useNativeDriver: true }),
        Animated.timing(pulse, { toValue: 0, duration: 0, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [fade, pulse]);

  // Wstecz zamyka karte, zamiast cofac ekran pod nia.
  React.useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      onGotIt();
      return true;
    });
    return () => sub.remove();
  }, [onGotIt]);

  const hole = rect
    ? {
        x: Math.max(0, rect.x - PAD),
        y: Math.max(0, rect.y - PAD),
        w: Math.min(W, rect.w + 2 * PAD),
        h: rect.h + 2 * PAD,
      }
    : null;

  const cardW = Math.min(W - 32 - insets.left - insets.right, CARD_MAX_W);
  const cardLeft = Math.max(16 + insets.left, (W - cardW) / 2);
  // Karta po tej stronie elementu, gdzie jest wiecej miejsca.
  const cardPos = !hole
    ? { top: Math.max(insets.top + 16, H / 2 - 110) }
    : hole.y + hole.h / 2 < H / 2
      ? { top: hole.y + hole.h + 14 }
      : { bottom: H - hole.y + 14 };

  return (
    <Animated.View style={[StyleSheet.absoluteFill, { opacity: fade }]} accessibilityViewIsModal>
      {hole ? (
        <>
          <Pressable style={[styles.dim, { left: 0, right: 0, top: 0, height: hole.y }]} onPress={onGotIt} />
          <Pressable style={[styles.dim, { left: 0, right: 0, top: hole.y + hole.h, bottom: 0 }]} onPress={onGotIt} />
          <Pressable style={[styles.dim, { left: 0, top: hole.y, width: hole.x, height: hole.h }]} onPress={onGotIt} />
          <Pressable
            style={[styles.dim, { left: hole.x + hole.w, right: 0, top: hole.y, height: hole.h }]}
            onPress={onGotIt}
          />
          {/* Sam element tez nie reaguje: najpierw karta, potem uzycie. */}
          <Pressable style={[styles.hole, { left: hole.x, top: hole.y, width: hole.w, height: hole.h }]} onPress={onGotIt} />
          <View pointerEvents="none" style={[styles.ring, { left: hole.x, top: hole.y, width: hole.w, height: hole.h }]} />
          <Animated.View
            pointerEvents="none"
            style={[
              styles.ring,
              {
                left: hole.x,
                top: hole.y,
                width: hole.w,
                height: hole.h,
                opacity: pulse.interpolate({ inputRange: [0, 1], outputRange: [0.7, 0] }),
                transform: [{ scale: pulse.interpolate({ inputRange: [0, 1], outputRange: [1, 1.08] }) }],
              },
            ]}
          />
        </>
      ) : (
        <Pressable style={[StyleSheet.absoluteFill, styles.dimFull]} onPress={onGotIt} />
      )}
      <View style={[styles.card, { left: cardLeft, width: cardW }, cardPos]}>
        <Text style={styles.title}>{tip.title}</Text>
        <Text style={styles.body}>{tip.body}</Text>
        <View style={styles.footer}>
          <Pressable onPress={onSkip} hitSlop={10} accessibilityRole="button">
            <Text style={styles.skip}>Skip all tips</Text>
          </Pressable>
          <Pressable onPress={onGotIt} style={styles.btn} accessibilityRole="button">
            <Text style={styles.btnText}>Got it</Text>
          </Pressable>
        </View>
      </View>
    </Animated.View>
  );
}

const DIM = 'rgba(0,0,0,0.72)';

const styles = StyleSheet.create({
  dim: { position: 'absolute', backgroundColor: DIM },
  dimFull: { backgroundColor: DIM },
  hole: { position: 'absolute' },
  ring: {
    position: 'absolute',
    borderWidth: 2,
    borderColor: theme.accentText,
    borderRadius: 12,
  },
  card: {
    position: 'absolute',
    padding: 16,
    borderRadius: 16,
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: theme.border,
  },
  title: { color: theme.fg, fontSize: 17, fontFamily: fonts.display },
  // Bez fontFamily, jak akapity w "What's new": z GeneralSans Android mierzyl tekst na mniej
  // linii, niz potem rysowal, i piata linia wypadala poza karte (emulator 2026-11-02).
  body: { color: theme.muted, fontSize: 14, lineHeight: 20, marginTop: 6 },
  footer: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: 14,
  },
  skip: { color: theme.muted, fontSize: 14, fontFamily: fonts.medium },
  btn: { paddingVertical: 9, paddingHorizontal: 20, borderRadius: 10, backgroundColor: theme.accent },
  btnText: { color: theme.fg, fontSize: 14, fontFamily: fonts.display },
});
