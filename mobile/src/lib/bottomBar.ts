/**
 * Wspolny stan dolnego paska zakladek: przewijanie listy na gore po stuknieciu w
 * aktywna zakladke i chowanie paska przy przewijaniu w dol.
 *
 * Pasek i listy sa rodzenstwem (HomeScreen renderuje pasek nad trescia sekcji), wiec
 * nie maja wspolnego rodzica, przez ktorego daloby sie przekazac ref. Zamiast wciskac
 * to w context, jest maly modul z jedna wartoscia Animated i jedna szyna zdarzen.
 *
 * Chowanie bez migania (uwaga Jana 2026-09-07): decyzja zapada po PRZEBYTEJ drodze w
 * jedna strone, nie po pojedynczym zdarzeniu scroll. Licznik zbiera delty w biezacym
 * kierunku i zeruje sie przy zmianie kierunku, wiec drganie palca o kilka pikseli nic
 * nie przelacza; trzeba przejechac `HIDE_AFTER` w dol albo `SHOW_AFTER` w gore.
 * Przy samej gorze listy pasek jest zawsze widoczny, przy samym dole tez (zeby nie
 * uciekal, gdy doladowuje sie nastepna strona). Overscroll (offset < 0) ignorujemy.
 */
import React from 'react';
import { Animated, Easing, NativeScrollEvent, NativeSyntheticEvent } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

/** Wysokosc samej pigulki, bez inset systemowego paska. */
// 8 (gora) + 40 (ikona) + 4 + ~14 (podpis) = 66, reszta to oddech pod podpisem. Przy 70
// podpis konczyl sie 3 dp nad krawedzia (pomiar na emulatorze 2026-09-08).
export const BOTTOM_BAR_HEIGHT = 76;
/** Odstep pigulki od dolu (nad inset). Eksport, zeby FAB zglaszania mogl wisiec wyzej. */
export const BOTTOM_BAR_GAP = 0;

/** 0 = pasek widoczny, 1 = schowany pod dolna krawedz. Native driver (transform). */
export const barHidden = new Animated.Value(0);
let hiddenNow = false;

export function setBarHidden(hidden: boolean) {
  if (hidden === hiddenNow) return;
  hiddenNow = hidden;
  Animated.timing(barHidden, {
    toValue: hidden ? 1 : 0,
    duration: 200,
    easing: Easing.out(Easing.cubic),
    useNativeDriver: true,
  }).start();
}

/** Ile trzeba przejechac w dol, zeby pasek sie schowal, i w gore, zeby wrocil. */
const HIDE_AFTER = 48;
const SHOW_AFTER = 24;
/** Przy takim offsecie od gory pasek zawsze widoczny. */
const TOP_ZONE = 80;
/** Tyle od konca tresci pasek zawsze widoczny. */
const BOTTOM_ZONE = 120;

/**
 * Handler `onScroll` dla listy sekcji. Zwraca stabilna funkcje; podepnij tez
 * `scrollEventThrottle={16}`.
 */
export function useAutoHideOnScroll() {
  const lastY = React.useRef(0);
  const acc = React.useRef(0);
  return React.useCallback((e: NativeSyntheticEvent<NativeScrollEvent>) => {
    const { contentOffset, contentSize, layoutMeasurement } = e.nativeEvent;
    const y = contentOffset.y;
    if (y < 0) return;
    const dy = y - lastY.current;
    lastY.current = y;
    if (y <= TOP_ZONE) {
      acc.current = 0;
      setBarHidden(false);
      return;
    }
    const remaining = contentSize.height - layoutMeasurement.height - y;
    if (remaining <= BOTTOM_ZONE) {
      acc.current = 0;
      setBarHidden(false);
      return;
    }
    // Zmiana kierunku zeruje licznik: liczy sie ciagla droga w jedna strone.
    if ((dy > 0 && acc.current < 0) || (dy < 0 && acc.current > 0)) acc.current = 0;
    acc.current += dy;
    if (acc.current > HIDE_AFTER) {
      setBarHidden(true);
      acc.current = 0;
    } else if (acc.current < -SHOW_AFTER) {
      setBarHidden(false);
      acc.current = 0;
    }
  }, []);
}

/** Dolny padding listy, zeby ostatni wiersz nie chowal sie pod paskiem. */
export function useBottomBarInset() {
  const insets = useSafeAreaInsets();
  return BOTTOM_BAR_HEIGHT + insets.bottom + 12;
}

// Szyna „przewin na gore": pasek emituje po stuknieciu w aktywna zakladke, lista
// biezacej sekcji slucha. Sekcje remontuja sie przy przelaczeniu (key={tab}), wiec
// w danej chwili sluchacz jest jeden.
type Listener = () => void;
const listeners = new Set<Listener>();

export function emitScrollTop() {
  listeners.forEach((l) => l());
}

export function useScrollTopListener(scrollToTop: () => void) {
  React.useEffect(() => {
    listeners.add(scrollToTop);
    return () => {
      listeners.delete(scrollToTop);
    };
  }, [scrollToTop]);
}
