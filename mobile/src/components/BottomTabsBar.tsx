/**
 * Dolny pasek zakladek: pigulka nad krawedzia ekranu, aktywna zakladke wskazuje
 * wypelniona kapsula pod ikona i podpisem, ktora PRZEJEZDZA do nowej zakladki.
 *
 * Historia. Od 2026-09-07 byl tu pierscien wokol ikony (wzor z reela Instagrama), ktory
 * przy zmianie rozciagal sie od starej ikony do nowej. 2026-11-02 Jan wybral kapsule
 * z MyPGallery: wieksza, widac ja katem oka, i jedzie jak sanki po pasku.
 *
 * Jak sie rusza. Kapsula ma stala szerokosc komorki i jedzie samym transformem na
 * sprezynie (native driver), wiec nie przelicza ukladu w kazdej klatce. Ikona i podpis
 * zmieniaja kolor od razu, kapsula dojezdza.
 *
 * Przytrzymaj i przesun (tez z MyPGallery): po przytrzymaniu paska kapsula idzie za
 * palcem, kazde przejscie na inna zakladke daje lekki tik, puszczenie otwiera zakladke
 * pod palcem. Krotkie stukniecie dziala jak dotad (Pressable), bo Pan rusza dopiero po
 * przytrzymaniu, a wtedy RNGH anuluje dotyk Pressable. Przytrzymanie bez zjechania z zakladki
 * Pan konczy tak jak stukniecie.
 *
 * Ksztalt (uwaga Jana 2026-09-07): pigulka nie jest zamknieta polokregiem od dolu,
 * tylko przycieta na krawedzi ekranu, jakby z niej wyrastala. Zaokraglone sa tylko
 * gorne rogi, dolne siedza na insecie systemowego paska.
 *
 * Pasek lezy NAD trescia (position absolute), a nie pod nia w kolumnie: przy
 * chowaniu na scroll odjezdza samym transformem (native driver) i tresc nie musi
 * sie przeliczac. Listy sekcji dokladaja sobie `useBottomBarInset()` do dolnego
 * paddingu. Przy otwartej klawiaturze (adjustResize wypychal pasek nad klawiature)
 * pasek znika w calosci; stukniecie w aktywna zakladke przewija liste na gore.
 *
 * Komorki mierzymy `onLayout` (flex:1 daje rowne komorki, ale szerokosc paska zalezy
 * od ekranu). Do pierwszego pomiaru kapsuly nie rysujemy.
 */
import { MaterialCommunityIcons } from '@expo/vector-icons';
import * as Haptics from 'expo-haptics';
import React from 'react';
import {
  Animated,
  Keyboard,
  LayoutChangeEvent,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Gesture, GestureDetector } from 'react-native-gesture-handler';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import {
  BOTTOM_BAR_GAP,
  BOTTOM_BAR_HEIGHT,
  barHidden,
  emitScrollTop,
  setBarHidden,
} from '../lib/bottomBar';
import { fonts, theme } from '../theme';

type IconName = React.ComponentProps<typeof MaterialCommunityIcons>['name'];

interface Props<T extends string> {
  tabs: readonly T[];
  icons: Record<T, IconName>;
  current: T;
  onSelect: (tab: T) => void;
}

const ICON_SIZE = 22;
/** Kapsula: odstep od brzegow komorki i od gory/dolu pigulki. */
const HL_INSET_X = 4;
const HL_TOP = 6;
const HL_HEIGHT = BOTTOM_BAR_HEIGHT - 14;
/** Pigulka ma paddingHorizontal, komorki zaczynaja sie za nim. */
const PILL_PAD_X = 6;
/** onLayout komorki liczy od zewnetrznej krawedzi pigulki, `left: 0` kapsuly od wewnetrznej
 *  (za obramowaniem); bez odjecia kapsula siedziala 1 px w prawo. */
const PILL_BORDER = 1;

export function BottomTabsBar<T extends string>({ tabs, icons, current, onSelect }: Props<T>) {
  const insets = useSafeAreaInsets();
  const activeIndex = Math.max(0, tabs.indexOf(current));

  const [keyboardUp, setKeyboardUp] = React.useState(false);
  React.useEffect(() => {
    const s1 = Keyboard.addListener('keyboardDidShow', () => setKeyboardUp(true));
    const s2 = Keyboard.addListener('keyboardDidHide', () => setKeyboardUp(false));
    return () => {
      s1.remove();
      s2.remove();
    };
  }, []);

  const totalHeight = BOTTOM_BAR_HEIGHT + insets.bottom + BOTTOM_BAR_GAP + 6;
  const translateY = barHidden.interpolate({ inputRange: [0, 1], outputRange: [0, totalHeight] });

  // Pozycje komorek (x, szerokosc) z onLayout.
  const [cells, setCells] = React.useState<Record<number, { x: number; w: number }>>({});
  const ready = tabs.every((_, i) => cells[i] != null);
  const onTabLayout = (i: number) => (e: LayoutChangeEvent) => {
    const { x, width } = e.nativeEvent.layout;
    setCells((p) => (p[i]?.x === x && p[i]?.w === width ? p : { ...p, [i]: { x, w: width } }));
  };

  // Zakladka pod palcem przy przytrzymaniu i przesuwaniu; null = nikt nie przesuwa.
  const [hover, setHover] = React.useState<number | null>(null);
  const shown = hover ?? activeIndex;

  const slide = React.useRef(new Animated.Value(0)).current;
  const placed = React.useRef(false);
  React.useEffect(() => {
    if (!ready) return;
    const to = cells[shown].x + HL_INSET_X - PILL_BORDER;
    // Pierwsze ustawienie bez jazdy, inaczej kapsula wjezdzalaby przy kazdym starcie.
    if (!placed.current) {
      slide.setValue(to);
      placed.current = true;
      return;
    }
    Animated.spring(slide, {
      toValue: to,
      damping: 20,
      stiffness: 260,
      mass: 0.8,
      useNativeDriver: true,
    }).start();
  }, [ready, cells, shown, slide]);

  // Indeks komorki pod x (wspolrzedne pigulki).
  const cellAt = React.useCallback(
    (x: number) => {
      const w = cells[0]?.w ?? 0;
      if (w <= 0) return activeIndex;
      return Math.max(0, Math.min(tabs.length - 1, Math.floor((x - PILL_BORDER - PILL_PAD_X) / w)));
    },
    [cells, tabs.length, activeIndex],
  );

  const hoverRef = React.useRef<number | null>(null);
  // Czy palec zjechal z zakladki, na ktorej zaczal. Bez tego wolne stukniecie (ponad 220 ms)
  // tez stawalo sie gestem, ktory anulowal Pressable, i aktywna zakladka przestawala
  // przewijac liste na gore (przeglad kodu 2.11.2026).
  const movedRef = React.useRef(false);
  const pan = React.useMemo(
    () =>
      Gesture.Pan()
        .activateAfterLongPress(220)
        .onStart((e) => {
          const i = cellAt(e.x);
          hoverRef.current = i;
          movedRef.current = false;
          setHover(i);
          Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
        })
        .onUpdate((e) => {
          const i = cellAt(e.x);
          if (i !== hoverRef.current) {
            hoverRef.current = i;
            movedRef.current = true;
            setHover(i);
            Haptics.selectionAsync().catch(() => {});
          }
        })
        .onEnd((_e, success) => {
          // Gest przerwany przez system (np. powiadomienie, gest wstecz) niczego nie otwiera.
          if (!success) return;
          const i = hoverRef.current;
          if (i == null) return;
          if (i !== activeIndex) {
            setBarHidden(false);
            onSelect(tabs[i]);
          } else if (!movedRef.current) {
            emitScrollTop();
          }
        })
        .onFinalize(() => {
          hoverRef.current = null;
          setHover(null);
        })
        // Bez Reanimated callbacki musza isc na watku JS (jak gesty w PlayerScreen),
        // inaczej gest nie startowal wcale (emulator 2026-11-02).
        .runOnJS(true),
    [cellAt, activeIndex, onSelect, tabs],
  );

  if (keyboardUp) return null;

  return (
    <Animated.View
      style={[
        styles.wrap,
        { paddingBottom: insets.bottom + BOTTOM_BAR_GAP, transform: [{ translateY }] },
      ]}
    >
      <GestureDetector gesture={pan}>
        <View style={styles.pill} collapsable={false}>
          {ready ? (
            <Animated.View
              pointerEvents="none"
              style={[
                styles.highlight,
                hover != null && styles.highlightHeld,
                { width: cells[0].w - HL_INSET_X * 2, transform: [{ translateX: slide }] },
              ]}
            />
          ) : null}
          {tabs.map((t, i) => {
            const active = i === shown;
            return (
              <Pressable
                key={t}
                style={styles.tab}
                hitSlop={6}
                accessibilityRole="tab"
                accessibilityLabel={t}
                accessibilityState={{ selected: i === activeIndex }}
                onLayout={onTabLayout(i)}
                onPress={() => {
                  if (i === activeIndex) {
                    emitScrollTop();
                    return;
                  }
                  Haptics.selectionAsync().catch(() => {});
                  setBarHidden(false);
                  onSelect(t);
                }}
              >
                <MaterialCommunityIcons
                  name={icons[t]}
                  size={ICON_SIZE}
                  color={active ? theme.fg : theme.muted}
                />
                <Text numberOfLines={1} style={[styles.label, active ? styles.labelActive : null]}>
                  {t}
                </Text>
              </Pressable>
            );
          })}
        </View>
      </GestureDetector>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    paddingHorizontal: 14,
    paddingTop: 6,
  },
  pill: {
    height: BOTTOM_BAR_HEIGHT,
    borderTopLeftRadius: 26,
    borderTopRightRadius: 26,
    borderBottomWidth: 0,
    backgroundColor: theme.card,
    borderWidth: PILL_BORDER,
    borderColor: theme.border,
    flexDirection: 'row',
    alignItems: 'flex-start',
    paddingHorizontal: PILL_PAD_X,
    overflow: 'hidden',
  },
  tab: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    height: HL_HEIGHT,
    marginTop: HL_TOP,
  },
  // Kapsula: akcent przygaszony, zeby bialy podpis i ikona mialy kontrast.
  highlight: {
    position: 'absolute',
    left: 0,
    top: HL_TOP,
    height: HL_HEIGHT,
    borderRadius: 18,
    backgroundColor: 'rgba(178,58,72,0.30)',
    borderWidth: 1,
    borderColor: 'rgba(199,82,96,0.45)',
  },
  // Przy przytrzymaniu i przesuwaniu kapsula mocniejsza, widac, ze pasek "trzyma" palec.
  highlightHeld: { backgroundColor: 'rgba(178,58,72,0.45)' },
  label: {
    marginTop: 4,
    color: theme.muted,
    fontSize: 11,
    fontFamily: fonts.medium,
    letterSpacing: 0.3,
  },
  labelActive: { color: theme.fg, fontFamily: fonts.display },
});
