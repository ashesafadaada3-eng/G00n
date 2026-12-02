/**
 * SceneTile, 2-col 16:9 grid item używany w listach scen
 * (Scenes, SiteScenes, PerformerScenes, StudioScenes, TagScenes).
 *
 * Per impeccable.style/slop + Jan feedback "większe miniaturki, mniej tekstu":
 *   - Thumb wypełnia szerokość kolumny (aspect 16:9)
 *   - Title do 2 linijek, weight 600, letter-spacing -0.2 (przy 1 linijce pełny tytuł
 *     widziało tylko 14,3% scen, mediana tytułu to 46 znaków). Gdy druga linia to studio,
 *     zdejmujemy jego nazwę z przodu tytułu, patrz `titleWithoutStudio`.
 *   - Pod tytułem: 1 linia uppercase micro-meta (studio | performers | tag, wybór per ekran)
 *   - Overlay na thumb: fav (top-left), duration (bottom-right), NEW (top-right gdy seenSince),
 *     ✓watched (top-right gdy finished)
 *   - Long-press → menu akcji sceny (SceneActionsContext)
 *   - Wyglad z ustawien (TileLayoutSheet, 2026-11-02): rogi, tytul pod miniatura / na niej /
 *     bez, ktore plakietki widac. Domyslny wyglad = opisany wyzej.
 *
 * Zostawia Pressable do parenta dla custom onLongPress (np. delete-from-favorites),
 * default onLongPress otwiera menu akcji.
 *
 * Used inline w 2-column FlatList:
 *   <FlatList
 *     numColumns={2}
 *     columnWrapperStyle={{ gap: 10, marginBottom: 14 }}
 *     renderItem={({ item }) => <SceneTile scene={item} secondLine="studio" />}
 *   />
 */
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { usePreferences } from '../PreferencesContext';
import { useSceneActions } from '../SceneActionsContext';
import { isNewScene } from '../lib/newScenes';
import { durationLabel } from '../lib/formatDuration';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import type { SceneOut } from '../types';
import { Thumb } from './Thumb';

export type SecondLine = 'studio' | 'performers' | 'date' | 'none';

interface Props {
  scene: SceneOut;
  secondLine?: SecondLine;
  /**
   * Pokazuj NEW badge gdy scene.created_at > seenSince. Używane na ekranach
   * Performer/Studio scenes, gdy user owner'ował fav, last_seen_at z favorite
   * jest porównywany ze sceną.
   */
  seenSince?: string;
  /**
   * Custom long-press handler (np. removal from favorites). Default = menu akcji
   * sceny (openActions).
   */
  onLongPress?: () => void;
}

/** 'tube:hqpornercom' → 'hqporner'. Kafelek pokazuje serwis, z którego jest miniatura,
 *  żeby było widać skąd scena pochodzi bez wchodzenia w szczegóły (element z makiety C). */
function sourceLabel(origin?: string | null): string | null {
  if (!origin) return null;
  const raw = origin.replace(/^tube:/, '').trim();
  if (!raw) return null;
  return raw.replace(/(com|net|org|xxx|tv|to)$/i, '') || raw;
}

/** 2160 → '4K', reszta → '1080p'. Pokazujemy TYLKO gdy jakość jest znana (6,5% scen),
 *  bo badge ma być faktem, nie zgadywaniem. */
function qualityLabel(p?: number | null): string | null {
  if (!p || p < 720) return null;
  return p >= 2160 ? '4K' : `${p}p`;
}

/**
 * Tytuł bez nazwy studia sklejonej z przodu, bo studio stoi linijkę niżej.
 *
 * Dotyczy 8,2% scen (pomiar na 200 tys. grywalnych, 2026-08-13): „MYLF - Aria's MILF
 * Temptation" nad metą „MYLF", „Thicc 18 - POV Action…" nad „THICC 18". Powtórzenie zjada
 * znaki w miejscu, gdzie ich brakuje najbardziej: mediana tytułu to 46 znaków, a w kolumnie
 * mieści się ~24 na linię.
 *
 * Gdy po zdjęciu zostaje mniej niż 12 znaków, ODDAJEMY tytuł nietknięty: lepsze
 * powtórzenie niż ogryzek w rodzaju „Scene 1".
 */
function titleWithoutStudio(title: string, studio?: string | null): string {
  const t = title.trim();
  const s = (studio || '').trim();
  if (!s || t.toLowerCase().indexOf(s.toLowerCase()) !== 0) return t;
  const rest = t.slice(s.length).replace(/^[\s\-–—:|·]+/, '');
  return rest.length >= 12 ? rest : t;
}

function SceneTileBase({ scene, secondLine = 'studio', seenSince, onLongPress }: Props) {
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  const { isSelecting, keeper, isMarked, openActions, toggleDuplicate } = useSceneActions();
  // Wyglad z Ustawien (TileLayoutSheet): rogi, tytul pod / na miniaturze / bez, plakietki.
  const { tileStyle: ts, gridColumns, tapToPlay } = usePreferences();
  const over = ts.title === 'over';

  // animated_thumbnail_url używamy tylko jako still-fallback gdy brak statycznej
  // (preview-on-hold usunięty, bug-report 5a6844db, gest nic nie robił).
  const displayUrl =
    scene.playback_sources.find((s) => s.thumbnail_url)?.thumbnail_url ??
    scene.playback_sources.find((s) => s.animated_thumbnail_url)?.animated_thumbnail_url;

  const isKeeper = keeper?.id === scene.id;
  const marked = isMarked(scene.id);

  const handlePress = () => {
    // Tryb wyboru duplikatów: tap zaznacza i odznacza. Kafelek keepera nie reaguje,
    // bo scena nie może być duplikatem samej siebie.
    if (isSelecting && !isKeeper) {
      toggleDuplicate(scene);
      return;
    }
    // "Tap to play" w Ustawieniach: stukniecie gra od razu, okragly przycisk otwiera szczegoly.
    navigation.navigate('SceneDetail', tapToPlay ? { id: scene.id, autoplay: true } : { id: scene.id });
  };

  const handleLongPress = () => {
    if (onLongPress) {
      onLongPress();
      return;
    }
    openActions(scene);
  };

  const dim = scene.finished === true;
  const isNew = isNewScene(scene, seenSince);
  const durLabel = durationLabel(scene.duration_sec);

  const qLabel = ts.quality ? qualityLabel(scene.max_quality_p) : null;
  const srcLabel = ts.site ? sourceLabel(scene.playback_sources.find((x) => x.origin)?.origin) : null;
  const titleText =
    secondLine === 'studio' ? titleWithoutStudio(scene.title, scene.studio?.name) : scene.title;

  // Tytul na miniaturze: plakietki ida do gornego wiersza (dol zajmuje tytul), wiec
  // zamiast pozycji absolutnych stoja w rzedzie.
  const inRow = over ? styles.inRow : null;
  const favEl = scene.is_favorite ? (
    <View style={[styles.favBadge, inRow]}>
      <Text style={styles.favBadgeText}>★</Text>
    </View>
  ) : null;
  const newEl = isNew ? (
    <View style={[styles.newBadge, inRow]}>
      <Text style={styles.newBadgeText}>NEW</Text>
    </View>
  ) : null;
  const watchedEl = dim ? (
    <View style={[styles.watchedBadge, inRow]}>
      <Text style={styles.watchedText}>✓</Text>
    </View>
  ) : null;
  const durEl =
    ts.duration && durLabel ? (
      <View style={[styles.durBadge, inRow]}>
        <Text style={styles.durText}>{durLabel}</Text>
      </View>
    ) : null;
  const qualEl = qLabel ? (
    <View style={[styles.qualBadge, inRow]}>
      <Text style={styles.qualText}>{qLabel}</Text>
    </View>
  ) : null;

  const meta = (() => {
    if (secondLine === 'none') return null;
    if (secondLine === 'studio') return scene.studio?.name || null;
    if (secondLine === 'performers') {
      if (scene.performers.length === 0) return null;
      const names = scene.performers.slice(0, 2).map((p) => p.canonical_name).join(', ');
      return scene.performers.length > 2 ? `${names} +${scene.performers.length - 2}` : names;
    }
    if (secondLine === 'date') return scene.release_date;
    return null;
  })();

  return (
    <Pressable
      style={[styles.tile, ts.title !== 'below' && styles.tileTight]}
      onPress={handlePress}
      onLongPress={handleLongPress}
      delayLongPress={300}
    >
      <View
        style={[
          styles.thumbWrap,
          { borderRadius: ts.radius },
          dim && styles.thumbDim,
          isSelecting && !isKeeper && !marked && styles.thumbSelectable,
          marked && styles.thumbMarked,
          isKeeper && styles.thumbKeeper,
        ]}
      >
        <Thumb url={displayUrl} style={styles.thumb} />
        {isKeeper || marked ? (
          <View style={[styles.dupBadge, isKeeper && styles.keepBadge]}>
            <Text style={[styles.dupBadgeText, isKeeper && styles.keepBadgeText]}>
              {isKeeper ? 'KEEP' : 'DUPLICATE'}
            </Text>
          </View>
        ) : null}
        {over ? (
          <>
            <LinearGradient
              colors={['transparent', 'rgba(0,0,0,0.88)']}
              style={[styles.overShade, ts.playButton && !isSelecting && styles.overShadeBtn]}
              pointerEvents="none"
            >
              <Text
                style={[styles.overTitle, gridColumns >= 3 && styles.overTitleSmall]}
                numberOfLines={gridColumns >= 3 ? 1 : 2}
              >
                {titleText}
              </Text>
              {srcLabel ? (
                <Text style={[styles.meta, styles.overMeta]} numberOfLines={1}>
                  {srcLabel}
                </Text>
              ) : null}
            </LinearGradient>
            {favEl || qualEl || newEl || watchedEl || durEl ? (
              <View style={styles.topRow} pointerEvents="none">
                <View style={styles.topGroup}>
                  {favEl}
                  {qualEl}
                </View>
                <View style={styles.topGroup}>
                  {newEl}
                  {watchedEl}
                  {durEl}
                </View>
              </View>
            ) : null}
          </>
        ) : (
          <>
            {favEl}
            {newEl}
            {watchedEl}
            {durEl}
            {qualEl}
          </>
        )}
        {/* Quick-play (user-request): tap ▶ = od razu graj najlepsze źródło (bez wchodzenia
            na SceneDetail). Autoplay resolvuje top-source na mount; z ustawioną domyślną
            jakością to 1 tap → wideo. Tap poza ▶ = szczegóły. Ukryte w trybie wyboru dup. */}
        {!isSelecting && ts.playButton ? (
          <Pressable
            style={over ? styles.playBtnCorner : styles.playBtn}
            hitSlop={6}
            onPress={() =>
              navigation.navigate('SceneDetail', tapToPlay ? { id: scene.id } : { id: scene.id, autoplay: true })
            }
            accessibilityLabel={tapToPlay ? 'Details' : 'Play'}
          >
            {tapToPlay ? (
              <MaterialCommunityIcons name="information-variant" size={18} color="#fff" />
            ) : (
              <Text style={styles.playBtnIcon}>▶</Text>
            )}
          </Pressable>
        ) : null}
      </View>
      {/* Dwie linie zamiast jednej: przy jednej pełny tytuł widziało 14,3% scen, przy
          dwóch widzi 54,4%. Kafelek rośnie o ~18 px, miniaturka zostaje bez zmian. */}
      {ts.title === 'below' ? (
        <Text style={[styles.title, dim && styles.titleDim]} numberOfLines={2}>
          {titleText}
        </Text>
      ) : null}
      {ts.title === 'below' && (meta || srcLabel) ? (
        <View style={styles.metaRow}>
          {meta ? (
            <Text style={[styles.meta, styles.metaMain]} numberOfLines={1}>
              {meta}
            </Text>
          ) : null}
          {srcLabel ? (
            <Text style={[styles.meta, styles.metaSource]} numberOfLines={1}>
              {srcLabel}
            </Text>
          ) : null}
        </View>
      ) : null}
    </Pressable>
  );
}

// Memoizowany, bez tego każda zmiana stanu parenta (np. pisanie w search-boxie na
// ScenesScreen) re-renderuje WSZYSTKIE zamontowane kafelki → jank klawiatury i scrolla
// (bug-report 5b7ca1e1). Props per item są stabilne (scene z react-query), więc shallow
// compare wystarcza.
export const SceneTile = React.memo(SceneTileBase);

const styles = StyleSheet.create({
  tile: { flex: 1, marginBottom: 14 },
  // Bez tekstu pod miniatura odstep miedzy rzedami jak miedzy kolumnami.
  tileTight: { marginBottom: 10 },
  // Plakietka w gornym wierszu (tytul na miniaturze) zamiast w rogu.
  inRow: { position: 'relative', top: 0, left: 0, right: 0, bottom: 0 },
  topRow: {
    position: 'absolute',
    top: 6,
    left: 6,
    right: 6,
    flexDirection: 'row',
    justifyContent: 'space-between',
  },
  topGroup: { flexDirection: 'row', gap: 4 },
  overShade: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    paddingTop: 22,
    paddingHorizontal: 8,
    paddingBottom: 6,
  },
  overTitle: {
    color: '#fff',
    fontSize: 13,
    fontFamily: fonts.display,
    letterSpacing: -0.2,
  },
  overShadeBtn: { paddingRight: 42 },
  overTitleSmall: { fontSize: 11 },
  overMeta: { color: 'rgba(255,255,255,0.7)', marginTop: 2 },
  thumbWrap: {
    width: '100%',
    aspectRatio: 16 / 9,
    borderRadius: 6,
    overflow: 'hidden',
    position: 'relative',
    backgroundColor: theme.bgElevated,
  },
  thumb: { width: '100%', height: '100%' },
  thumbDim: { opacity: 0.45 },
  thumbSelectable: { borderWidth: 2, borderColor: theme.accentText, opacity: 0.85 },
  // Zaznaczony duplikat gaśnie, bo za chwilę zniknie. Keeper zostaje jasny i dostaje
  // grubszą ramkę, żeby przy kilku zaznaczeniach było widać, w co się scala.
  thumbMarked: { borderWidth: 2, borderColor: theme.fg, opacity: 0.55 },
  thumbKeeper: { borderWidth: 3, borderColor: theme.accent, opacity: 1 },
  dupBadge: {
    position: 'absolute',
    top: 6,
    left: 6,
    backgroundColor: theme.accent,
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 4,
  },
  dupBadgeText: { color: theme.fg, fontSize: 9, fontWeight: '800', letterSpacing: 0.6 },
  keepBadge: { backgroundColor: theme.fg },
  keepBadgeText: { color: theme.accent },
  favBadge: {
    position: 'absolute',
    top: 6,
    left: 6,
    backgroundColor: 'rgba(0,0,0,0.7)',
    paddingHorizontal: 5,
    paddingVertical: 1,
    borderRadius: 6,
  },
  favBadgeText: { color: theme.accentText, fontSize: 11, fontWeight: '700' },
  newBadge: {
    position: 'absolute',
    top: 6,
    right: 6,
    backgroundColor: theme.accent,
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 4,
  },
  newBadgeText: { color: theme.fg, fontSize: 9, fontWeight: '800', letterSpacing: 0.6 },
  watchedBadge: {
    position: 'absolute',
    top: 6,
    right: 6,
    backgroundColor: 'rgba(0,0,0,0.78)',
    width: 20,
    height: 20,
    borderRadius: 999,
    alignItems: 'center',
    justifyContent: 'center',
  },
  watchedText: { color: theme.fg, fontSize: 11, fontWeight: '700' },
  // Jakość w LEWYM dolnym rogu (czas jest w prawym), ten sam ciężar wizualny, żeby
  // miniaturka dalej niosła kafelek. Kierunek A: chrome ma być cichy.
  qualBadge: {
    position: 'absolute',
    bottom: 6,
    left: 6,
    backgroundColor: 'rgba(0,0,0,0.78)',
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 4,
  },
  qualText: { color: theme.fg, fontSize: 10, fontFamily: fonts.mono, letterSpacing: 0.3 },
  metaRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 3 },
  metaMain: { flexShrink: 1 },
  metaSource: { color: theme.mutedDim },
  durBadge: {
    position: 'absolute',
    bottom: 6,
    right: 6,
    backgroundColor: 'rgba(0,0,0,0.78)',
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 4,
  },
  playBtn: {
    position: 'absolute',
    left: '50%',
    top: '50%',
    marginLeft: -18,
    marginTop: -18,
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: 'rgba(0,0,0,0.5)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.35)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  // Tytul na miniaturze: srodek zaslanialby tekst, wiec przycisk idzie w prawy dolny rog.
  playBtnCorner: {
    position: 'absolute',
    right: 6,
    bottom: 7,
    width: 30,
    height: 30,
    borderRadius: 15,
    backgroundColor: 'rgba(0,0,0,0.5)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.35)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  playBtnIcon: { color: '#fff', fontSize: 15, marginLeft: 2 },
  durText: {
    color: theme.fg,
    fontSize: 11,
    fontFamily: fonts.mono,
    fontVariant: ['tabular-nums'],
  },
  title: {
    color: theme.fg,
    fontSize: 14,
    fontFamily: fonts.display,
    marginTop: 8,
    letterSpacing: -0.2,
  },
  titleDim: { color: theme.muted },
  meta: {
    color: theme.muted,
    fontSize: 10,
    fontFamily: fonts.mono,
    letterSpacing: 0.5,
    textTransform: 'uppercase',
  },
});

/**
 * Props siatki scen dla danej liczby kolumn (1/2/3, z PreferencesContext).
 * `key` wymusza remount FlatListy przy zmianie numColumns (RN nie wspiera zmiany w locie).
 * columnWrapperStyle TYLKO gdy cols>1, przy 1 kolumnie RN rzuca jeśli ustawione.
 */
export function sceneGridProps(cols: number) {
  return {
    key: `scenegrid-${cols}`,
    numColumns: cols,
    columnWrapperStyle: cols > 1 ? { gap: 10 } : undefined,
    // Perf (bug-report 5b7ca1e1): removeClippedSubviews zostaje false (inaczej expo-image
    // blankuje miniaturki po scrollu), więc okno renderowania ograniczamy ręcznie,
    // bez tego długa lista trzyma setki kafelków z obrazami → jank + obciążenie telefonu.
    // windowSize 7 ≈ ~3 ekrany w pamięci. Dotyczy wszystkich siatek scen.
    removeClippedSubviews: false,
    windowSize: 7,
    maxToRenderPerBatch: 8,
    initialNumToRender: 8,
    updateCellsBatchingPeriod: 50,
    // NIE dodawaj tu z powrotem `maintainVisibleContentPosition`. Byla tu jako anti-jank
    // (przy sort=created_at scrapery dosypuja sceny na gore, wiec refetch potrafil szarpnac
    // trescia pod palcem), ale w React Native 0.76.9 ta wlasciwosc wywala apke NA AMEN:
    // MaintainVisibleScrollPositionHelper.getUIManagerModule() robi assertNotNull i gdy
    // ScrollView powstaje w momencie, w ktorym UIManager jest niedostepny, leci
    // AssertionError o poziomie fatal. GOON-1S: 53 wystapienia u 35 osob od 2026-07-03,
    // wylacznie ten jeden lancuch przyczyn. Skakanie listy jest gorsze niz nic, ale crash
    // jest gorszy od skakania. Do rozwazenia ponownie po podniesieniu React Native.
  };
}
