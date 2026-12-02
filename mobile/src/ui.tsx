import { MaterialCommunityIcons } from '@expo/vector-icons';
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import type { RootStackParamList } from './navigation';
/**
 * Wspólny zestaw kontrolek nagłówka ekranów-list (Scenes, Movies, Sites, JAV, Anime).
 *
 * Po co: każdy ekran miał WŁASNĄ kopię stylów `search`/`toolbar`/przycisku filtra,
 * definiowaną niezależnie, więc rozjechały się na wszystkim naraz (zgłoszenie 2026-08-18,
 * cztery zrzuty obok siebie): róg pola 12 vs 10, ramka 1,5 vs 1, font 16 vs 14, odstępy
 * 12 vs 8, dwa promienie pigułek (8 i 12), a etykiety miały `fontWeight:'700'` BEZ
 * `fontFamily` — RN nie syntezuje pogrubienia dla fontu custom, więc renderowały się
 * chudym Regularem (stąd wrażenie „innych czcionek"). Jeden moduł = jeden wygląd.
 *
 * Zasady: jedna wysokość kontrolek w wierszu (pole = przycisk filtra), jeden promień,
 * jedna ramka, waga przez `fontFamily` (nigdy przez `fontWeight` na custom foncie),
 * stan aktywny robi kolor (accentText + delikatny tint), nie kształt.
 */
import React from 'react';
import {
  Animated,
  Dimensions,
  Easing,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleProp,
  StyleSheet,
  Text,
  TextInput,
  TextInputProps,
  View,
  ViewStyle,
} from 'react-native';
import { Gesture, GestureDetector, GestureHandlerRootView } from 'react-native-gesture-handler';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { fonts, theme } from './theme';

/** Poziomy padding treści list i wysokość kontrolek w wierszu narzędzi. Wspólne, żeby
 *  pola i przyciski na każdej zakładce zaczynały się i kończyły w tej samej linii. */
export const SCREEN_PAD_H = 16;
export const SCREEN_PAD_TOP = 14;
export const CONTROL_H = 44;
const RADIUS = 12;

/** Pole wyszukiwania. Ramka focus zarządzana wewnątrz, żeby każdy ekran nie powtarzał
 *  tego samego `searchFocused`. Wypełnia szerokość (flex:1) w wierszu z przyciskiem. */
export function SearchInput(props: TextInputProps) {
  const [focused, setFocused] = React.useState(false);
  return (
    <TextInput
      placeholderTextColor={theme.muted}
      autoCapitalize="none"
      {...props}
      onFocus={(e) => {
        setFocused(true);
        props.onFocus?.(e);
      }}
      onBlur={(e) => {
        setFocused(false);
        props.onBlur?.(e);
      }}
      style={[styles.search, focused && styles.searchFocused, props.style]}
    />
  );
}

/**
 * Kwadratowy przycisk z ikona zamiast pigulki z napisem. `badge` to licznik w rogu
 * (np. liczba aktywnych filtrow), pokazywany tylko gdy > 0.
 */
export function IconButton({
  icon,
  active,
  badge,
  onPress,
  accessibilityLabel,
}: {
  icon: React.ComponentProps<typeof MaterialCommunityIcons>['name'];
  active?: boolean;
  badge?: number;
  onPress?: () => void;
  accessibilityLabel: string;
}) {
  return (
    <Pressable
      onPress={onPress}
      hitSlop={6}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      style={[styles.iconBtn, active && styles.pillActive]}
    >
      <MaterialCommunityIcons name={icon} size={22} color={active ? theme.accentText : theme.fg} />
      {badge && badge > 0 ? (
        <View style={styles.badge}>
          <Text style={styles.badgeText}>{badge}</Text>
        </View>
      ) : null}
    </Pressable>
  );
}

/**
 * Wejscie do ustawien. Gorna belka znikla (2026-09-07), wiec kolo zebate siedzi w
 * wierszu narzedzi kazdej sekcji; darowizna i zmiana backendu sa w ustawieniach.
 */
export function SettingsButton() {
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  return (
    <IconButton
      icon="cog-outline"
      accessibilityLabel="Settings"
      onPress={() => navigation.navigate('AppLockSettings')}
    />
  );
}

/**
 * Ikona w prawym rogu natywnego naglowka (ulubione, ukryj). Jeden rozmiar i kolor
 * na wszystkich ekranach zamiast znakow ★ i 🚫 w roznych rozmiarach.
 */
export function HeaderIconButton({
  icon,
  active,
  muted,
  onPress,
  disabled,
  accessibilityLabel,
}: {
  icon: React.ComponentProps<typeof MaterialCommunityIcons>['name'];
  active?: boolean;
  /** Drugorzedna akcja (np. ukryj): szary zamiast koloru tekstu. */
  muted?: boolean;
  onPress?: () => void;
  disabled?: boolean;
  accessibilityLabel: string;
}) {
  const color = active ? theme.accentText : muted ? theme.mutedDim : theme.muted;
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      hitSlop={12}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      style={({ pressed }) => [styles.headerIcon, pressed && { opacity: 0.6 }]}
    >
      <MaterialCommunityIcons name={icon} size={24} color={color} />
    </Pressable>
  );
}

/** Wiersz narzędzi: pole + przyciski, jednakowy odstęp i margines na każdym ekranie. */
export function Toolbar({ children }: { children: React.ReactNode }) {
  return <View style={styles.toolbar}>{children}</View>;
}

export interface SegmentTab<T extends string> {
  key: T;
  label: string;
  /** Liczba po etykiecie (np. 200+), pomijana gdy pusta albo 0. */
  count?: number | string;
  /** Nowe pozycje: czerwony licznik w rogu, jak na IconButton. */
  badge?: number;
}

/**
 * Zakladki ekranu w jednym wierszu o wysokosci pola wyszukiwania (2026-09-15). Wczesniej
 * ekrany podrzedne mialy pod naglowkiem osobny wiersz zakladek, pod nim wiersz z
 * licznikiem i ikonami, a ulubione jeszcze etykiete i podpowiedz, czyli trzy albo cztery
 * linie zanim zaczynala sie lista. Teraz zakladki siedza w Toolbarze obok ikon.
 */
export function SegmentTabs<T extends string>({
  tabs,
  value,
  onChange,
  style,
}: {
  tabs: SegmentTab<T>[];
  value: T;
  onChange: (key: T) => void;
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <View style={[styles.segWrap, style]} accessibilityRole="tablist">
      {tabs.map((t) => {
        const on = t.key === value;
        const showCount = t.count !== undefined && t.count !== 0 && t.count !== '';
        return (
          <Pressable
            key={t.key}
            onPress={() => onChange(t.key)}
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            accessibilityLabel={showCount ? `${t.label}, ${t.count}` : t.label}
            style={[styles.seg, on && styles.segActive]}
          >
            <Text numberOfLines={1} style={[styles.segText, on && styles.segTextActive]}>
              {t.label}
            </Text>
            {showCount ? (
              <Text numberOfLines={1} style={styles.segCount}>
                {t.count}
              </Text>
            ) : null}
            {t.badge && t.badge > 0 ? (
              <View style={styles.badge}>
                <Text style={styles.badgeText}>+{t.badge}</Text>
              </View>
            ) : null}
          </Pressable>
        );
      })}
    </View>
  );
}

interface OverlayProps {
  visible: boolean;
  onRequestClose: () => void;
  /** Tekst dostaje styl tytułu; element (np. zakładki) renderuje się tak, jak jest. */
  title?: React.ReactNode;
  /** Prawa strona nagłówka (Skip, Reset, licznik kroku). */
  headerRight?: React.ReactNode;
  /** Przyciski przypięte pod treścią, widoczne niezależnie od jej długości. */
  footer?: React.ReactNode;
  children: React.ReactNode;
}

/**
 * Wejscie i wyjscie okien (2026-10-31, porownanie z MyPGallery). Modal z animationType
 * "slide" przesuwal caly ekran razem z ciemnym tlem, a "fade" pokazywal karte bez ruchu.
 * Tu Modal nie ma wlasnej animacji: tlo sciemnia sie osobno, karta wchodzi sprezyna,
 * a przy zamykaniu Modal zostaje zamontowany, az animacja wyjscia sie skonczy.
 * `progress` 0 = schowane, 1 = otwarte; sprezyna moze lekko przestrzelic za 1.
 */
export function useOverlayTransition(visible: boolean) {
  const progress = React.useRef(new Animated.Value(0)).current;
  const [mounted, setMounted] = React.useState(visible);
  React.useEffect(() => {
    if (visible) {
      setMounted(true);
      Animated.spring(progress, {
        toValue: 1,
        damping: 24,
        stiffness: 260,
        mass: 0.9,
        useNativeDriver: true,
      }).start();
    } else {
      Animated.timing(progress, {
        toValue: 0,
        duration: 170,
        easing: Easing.in(Easing.quad),
        useNativeDriver: true,
      }).start(({ finished }) => {
        if (finished) setMounted(false);
      });
    }
  }, [visible, progress]);
  return { mounted, progress };
}

/** Przezroczystosc tla i karty z `progress`, bez przestrzelenia sprezyny. */
function fadeOf(progress: Animated.Value) {
  return progress.interpolate({ inputRange: [0, 1], outputRange: [0, 1], extrapolate: 'clamp' });
}

/** Wysuwanie z dolu: `progress` 0 = arkusz pod ekranem, 1 = na miejscu. */
function slideOf(progress: Animated.Value, height: number) {
  return progress.interpolate({ inputRange: [0, 1], outputRange: [height, 0] });
}

/**
 * Przeciaganie arkusza w dol (za uchwyt albo naglowek) zamyka go, jak w MyPGallery.
 * Tylko ruch w dol, tapniecia w przyciski naglowka przechodza dalej. Gest z RNGH:
 * PanResponder w Modalu na Androidzie nie dostawal ruchu (sprawdzone na emulatorze),
 * a RNGH dziala, gdy tresc Modala ma wlasny GestureHandlerRootView.
 */
function useDragToClose(onRequestClose: () => void) {
  const drag = React.useRef(new Animated.Value(0)).current;
  const closeRef = React.useRef(onRequestClose);
  closeRef.current = onRequestClose;
  const gesture = React.useMemo(
    () =>
      Gesture.Pan()
        .activeOffsetY(8)
        .failOffsetX([-20, 20])
        .onUpdate((e) => drag.setValue(Math.max(0, e.translationY)))
        .onEnd((e) => {
          if (e.translationY > 110 || e.velocityY > 900) closeRef.current();
          Animated.spring(drag, { toValue: 0, damping: 20, stiffness: 240, useNativeDriver: true }).start();
        })
        .onFinalize((_e, success) => {
          if (!success) Animated.spring(drag, { toValue: 0, useNativeDriver: true }).start();
        })
        .runOnJS(true),
    [drag],
  );
  return { drag, gesture };
}

/**
 * Wspólna rama okien (audyt UI 2026-10-15). Każde okno miało własną kopię tła, karty i
 * przewijania, część bez limitu wysokości, więc przy długiej treści, dużej czcionce albo
 * w poziomie wyjeżdżały poza ekran razem z przyciskami. Tu: karta max 85% wysokości,
 * treść przewija się i kurczy (flexShrink), nagłówek i stopka zostają na miejscu.
 */
export function Dialog({ visible, onRequestClose, title, headerRight, footer, children }: OverlayProps) {
  const { mounted, progress } = useOverlayTransition(visible);
  const fade = fadeOf(progress);
  const scale = progress.interpolate({ inputRange: [0, 1], outputRange: [0.92, 1] });
  return (
    <Modal visible={mounted} transparent animationType="none" onRequestClose={onRequestClose}>
      <Animated.View style={[StyleSheet.absoluteFill, styles.dialogScrim, { opacity: fade }]} />
      <KeyboardAvoidingView
        style={styles.dialogBackdrop}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <Animated.View style={[styles.dialogCard, { opacity: fade, transform: [{ scale }] }]}>
          <OverlayHeader title={title} headerRight={headerRight} />
          <OverlayBody>{children}</OverlayBody>
          {footer ? <View style={styles.overlayFooter}>{footer}</View> : null}
        </Animated.View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

/**
 * Arkusz od dołu, ta sama zasada co Dialog. Dolny odstęp dolicza wcięcie systemowe
 * (pasek gestów, home indicator), wcześniej przyciski stopki leżały pod paskiem.
 * Stuknięcie w tło nad arkuszem albo przeciągnięcie za uchwyt w dół zamyka.
 */
export function BottomSheet({ visible, onRequestClose, title, headerRight, footer, children }: OverlayProps) {
  const insets = useSafeAreaInsets();
  const { mounted, progress } = useOverlayTransition(visible);
  const { drag, gesture } = useDragToClose(onRequestClose);
  const [height, setHeight] = React.useState(() => Dimensions.get('window').height);
  const translateY = Animated.add(slideOf(progress, height), drag);
  return (
    <Modal visible={mounted} transparent animationType="none" onRequestClose={onRequestClose}>
      <GestureHandlerRootView style={styles.modalRoot}>
        <Animated.View style={[StyleSheet.absoluteFill, styles.sheetScrim, { opacity: fadeOf(progress) }]} />
        <KeyboardAvoidingView
          style={styles.sheetBackdrop}
          behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        >
          <Pressable
            style={styles.sheetBackdropTap}
            onPress={onRequestClose}
            accessibilityRole="button"
            accessibilityLabel="Close"
          />
          <Animated.View
            onLayout={(e) => setHeight(e.nativeEvent.layout.height)}
            style={[styles.sheet, { paddingBottom: 16 + insets.bottom, transform: [{ translateY }] }]}
          >
            <GestureDetector gesture={gesture}>
              <View collapsable={false}>
                <View style={styles.sheetHandleArea}>
                  <View style={styles.sheetHandle} />
                </View>
                <OverlayHeader title={title} headerRight={headerRight} />
              </View>
            </GestureDetector>
            <OverlayBody>{children}</OverlayBody>
            {footer ? <View style={styles.overlayFooter}>{footer}</View> : null}
          </Animated.View>
        </KeyboardAvoidingView>
      </GestureHandlerRootView>
    </Modal>
  );
}

/**
 * Ta sama animacja dla arkuszy z wlasnym wygladem (ekrany ze stylem `sheet` u siebie):
 * dzieci to sam arkusz, przyklejony do dolu. Tlo przyciemnia sie osobno, tapniecie w nie
 * zamyka. Bez przeciagania: te arkusze maja w srodku przewijane listy, ktore by sie z nim
 * gryzly (BottomSheet ciagnie sie tylko za uchwyt i naglowek).
 */
export function SheetModal({
  visible,
  onRequestClose,
  children,
}: {
  visible: boolean;
  onRequestClose: () => void;
  children: React.ReactNode;
}) {
  const { mounted, progress } = useOverlayTransition(visible);
  const [height, setHeight] = React.useState(() => Dimensions.get('window').height);
  const translateY = slideOf(progress, height);
  return (
    <Modal visible={mounted} transparent animationType="none" onRequestClose={onRequestClose}>
      <Animated.View style={[StyleSheet.absoluteFill, styles.sheetScrim, { opacity: fadeOf(progress) }]} />
      <View style={styles.sheetBackdrop}>
        <Pressable
          style={styles.sheetBackdropTap}
          onPress={onRequestClose}
          accessibilityRole="button"
          accessibilityLabel="Close"
        />
        <Animated.View
          onLayout={(e) => setHeight(e.nativeEvent.layout.height)}
          style={{ transform: [{ translateY }] }}
        >
          {children}
        </Animated.View>
      </View>
    </Modal>
  );
}

/** Okno na srodku z wlasnym wygladem: przyciemnienie i karta z lekkim powiekszeniem. */
export function CardModal({
  visible,
  onRequestClose,
  children,
}: {
  visible: boolean;
  onRequestClose?: () => void;
  children: React.ReactNode;
}) {
  const { mounted, progress } = useOverlayTransition(visible);
  const fade = fadeOf(progress);
  const scale = progress.interpolate({ inputRange: [0, 1], outputRange: [0.92, 1] });
  return (
    <Modal visible={mounted} transparent animationType="none" onRequestClose={onRequestClose}>
      <Animated.View style={[StyleSheet.absoluteFill, styles.dialogScrim, { opacity: fade }]} />
      <Animated.View style={[StyleSheet.absoluteFill, { opacity: fade, transform: [{ scale }] }]}>
        {children}
      </Animated.View>
    </Modal>
  );
}

function OverlayHeader({ title, headerRight }: Pick<OverlayProps, 'title' | 'headerRight'>) {
  if (title == null && headerRight == null) return null;
  return (
    <View style={styles.overlayHeader}>
      {typeof title === 'string' ? (
        <Text style={styles.overlayTitle} accessibilityRole="header">
          {title}
        </Text>
      ) : (
        <View style={styles.overlayHeaderMain}>{title}</View>
      )}
      {headerRight}
    </View>
  );
}

function OverlayBody({ children }: { children: React.ReactNode }) {
  return (
    <ScrollView
      style={styles.overlayBody}
      contentContainerStyle={styles.overlayBodyContent}
      keyboardShouldPersistTaps="handled"
    >
      {children}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  // Tlo przyciemnia sie osobnym widokiem (animacja), tu tylko ulozenie karty.
  dialogScrim: { backgroundColor: 'rgba(0,0,0,0.7)' },
  dialogBackdrop: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 24,
  },
  dialogCard: {
    width: '100%',
    maxWidth: 520,
    maxHeight: '85%',
    backgroundColor: theme.bgElevated,
    borderRadius: 16,
    borderColor: theme.border,
    borderWidth: 1,
    padding: 20,
  },
  sheetScrim: { backgroundColor: 'rgba(0,0,0,0.6)' },
  modalRoot: { flex: 1 },
  sheetBackdrop: {
    flex: 1,
    justifyContent: 'flex-end',
  },
  sheetBackdropTap: { flex: 1 },
  sheet: {
    maxHeight: '85%',
    backgroundColor: theme.bgElevated,
    borderTopLeftRadius: 20,
    borderTopRightRadius: 20,
    paddingHorizontal: 20,
    paddingTop: 6,
  },
  // Uchwyt arkusza: znak, ze da sie go sciagnac w dol.
  sheetHandleArea: { alignItems: 'center', paddingTop: 4, paddingBottom: 10 },
  sheetHandle: { width: 40, height: 4, borderRadius: 2, backgroundColor: 'rgba(255,255,255,0.25)' },
  overlayHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
    marginBottom: 12,
  },
  overlayHeaderMain: { flex: 1 },
  overlayTitle: { flexShrink: 1, color: theme.fg, fontFamily: fonts.display, fontSize: 20 },
  // flexGrow 0: krótka treść nie rozpycha okna. flexShrink 1: długa oddaje miejsce stopce.
  overlayBody: { flexGrow: 0, flexShrink: 1 },
  overlayBodyContent: { paddingBottom: 4 },
  overlayFooter: { marginTop: 12 },
  toolbar: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 12 },
  headerIcon: { paddingHorizontal: 6, paddingVertical: 4 },
  iconBtn: {
    width: CONTROL_H,
    height: CONTROL_H,
    borderRadius: RADIUS,
    backgroundColor: theme.card,
    borderColor: theme.borderStrong,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  badge: {
    position: 'absolute',
    top: -6,
    right: -6,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    paddingHorizontal: 4,
    backgroundColor: theme.accent,
    alignItems: 'center',
    justifyContent: 'center',
  },
  badgeText: { color: theme.fg, fontSize: 11, fontFamily: fonts.display },
  search: {
    flex: 1,
    height: CONTROL_H,
    backgroundColor: theme.card,
    borderColor: theme.borderStrong,
    borderWidth: 1,
    borderRadius: RADIUS,
    color: theme.fg,
    paddingHorizontal: 14,
    fontFamily: fonts.body,
    fontSize: 15,
  },
  searchFocused: { borderColor: theme.borderFocus },
  pillActive: { borderColor: theme.accentText, backgroundColor: `${theme.accent}1A` },
  segWrap: {
    flex: 1,
    height: CONTROL_H,
    flexDirection: 'row',
    padding: 3,
    gap: 3,
    backgroundColor: theme.card,
    borderColor: theme.borderStrong,
    borderWidth: 1,
    borderRadius: RADIUS,
  },
  seg: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 5,
    paddingHorizontal: 4,
    borderRadius: RADIUS - 3,
    borderWidth: 1,
    borderColor: 'transparent',
  },
  segActive: { borderColor: theme.accentText, backgroundColor: `${theme.accent}1A` },
  segText: { fontFamily: fonts.medium, fontSize: 14, color: theme.muted, flexShrink: 1 },
  segTextActive: { color: theme.accentText },
  segCount: { fontFamily: fonts.body, fontSize: 12, color: theme.mutedDim },
});
