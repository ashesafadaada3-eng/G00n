// Czytnik komiksow (26.11.2026), jak w MyPGallery: strony jedna pod druga na pelna szerokosc,
// bez klikania "nastepna strona". Pod koniec rozdzialu sam doklada nastepny rozdzial. Kilka
// kolejnych stron pobiera z wyprzedzeniem, a miejsce (rozdzial i strona) zapisuje co chwile.
// Stukniecie pokazuje i chowa pasek z tytulem.
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQueryClient } from '@tanstack/react-query';
import { Image } from 'expo-image';
import { StatusBar } from 'expo-status-bar';
import React from 'react';
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
  ViewToken,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { useClient } from '../ClientContext';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import type { ComicPages } from '../types';

type Nav = NativeStackNavigationProp<RootStackParamList, 'ComicReader'>;

type Item =
  | { key: string; kind: 'page'; url: string; chapter: ComicPages; index: number }
  | { key: string; kind: 'chapter'; chapter: ComicPages }
  | { key: string; kind: 'earlier'; chapter: ComicPages; hidden: number };

// Wysokosc strony przed wczytaniem (typowa strona komiksu 1:1.45); potem prawdziwe proporcje.
const DEFAULT_ASPECT = 1.45;
const PREFETCH_AHEAD = 4;
const SAVE_DEBOUNCE_MS = 1500;
// Animowane strony (GIF, animowany WebP) graja tylko w tym promieniu od widocznych; reszta stoi
// na pierwszej klatce. Dekoder animacji trzyma kilka buforow pelnej klatki na kazda grajaca
// strone, a FlatList trzyma zamontowanych kilka ekranow naprzod, wiec rozdzial z samych GIF-ow
// zapychal sterte 256 MB (GOON-DC, DJ, DN, 27-29.11.2026).
const ANIMATE_RADIUS = 1;

export function ComicReaderScreen() {
  const client = useClient();
  const queryClient = useQueryClient();
  const navigation = useNavigation<Nav>();
  const route = useRoute<RouteProp<RootStackParamList, 'ComicReader'>>();
  const { comicId, chapterId, page = 0 } = route.params;
  const insets = useSafeAreaInsets();
  const { width } = useWindowDimensions();

  const [chapters, setChapters] = React.useState<ComicPages[]>([]);
  // Wznowienie w srodku rozdzialu: strony przed nia schowane za przyciskiem "earlier pages".
  const [skipFirst, setSkipFirst] = React.useState(Math.max(0, page));
  const [aspects, setAspects] = React.useState<Record<string, number>>({});
  const [error, setError] = React.useState<string | null>(null);
  const [loadingNext, setLoadingNext] = React.useState(false);
  const [nextError, setNextError] = React.useState<string | null>(null);
  const [overlay, setOverlay] = React.useState(true);
  const [current, setCurrent] = React.useState<{ chapter: ComicPages; index: number } | null>(null);
  // Zakres indeksow listy widocznych na ekranie (do wlaczania animacji tylko w poblizu).
  const [visibleRange, setVisibleRange] = React.useState<[number, number]>([0, 2]);

  const loadFirst = React.useCallback(async () => {
    setError(null);
    try {
      const first = await client.getComicPages(chapterId);
      setChapters([first]);
      if (skipFirst >= first.pages.length) setSkipFirst(0);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, chapterId]);

  React.useEffect(() => {
    loadFirst();
  }, [loadFirst]);

  // Pasek znika sam po chwili czytania.
  React.useEffect(() => {
    if (!overlay || !chapters.length) return;
    const t = setTimeout(() => setOverlay(false), 2500);
    return () => clearTimeout(t);
  }, [overlay, chapters.length]);

  const last = chapters[chapters.length - 1];
  const loadNext = React.useCallback(async () => {
    if (!last?.next_chapter_id || loadingNext) return;
    setLoadingNext(true);
    setNextError(null);
    try {
      const next = await client.getComicPages(last.next_chapter_id);
      setChapters((prev) => (prev.some((c) => c.chapter_id === next.chapter_id) ? prev : [...prev, next]));
    } catch (e) {
      setNextError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingNext(false);
    }
  }, [client, last, loadingNext]);

  const items = React.useMemo<Item[]>(() => {
    const out: Item[] = [];
    chapters.forEach((ch, ci) => {
      if (ci > 0) out.push({ key: `h-${ch.chapter_id}`, kind: 'chapter', chapter: ch });
      const from = ci === 0 ? Math.min(skipFirst, ch.pages.length - 1) : 0;
      if (ci === 0 && from > 0) out.push({ key: `e-${ch.chapter_id}`, kind: 'earlier', chapter: ch, hidden: from });
      ch.pages.forEach((url, index) => {
        if (index >= from) out.push({ key: `${ch.chapter_id}-${index}`, kind: 'page', url, chapter: ch, index });
      });
    });
    return out;
  }, [chapters, skipFirst]);

  // ------------------------------------------------------------ postep i wyprzedzenie

  const pendingSave = React.useRef<{ chapterId: string; index: number; finished: boolean } | null>(null);
  const saveTimer = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const flushSave = React.useCallback(() => {
    const p = pendingSave.current;
    if (!p) return;
    pendingSave.current = null;
    client
      .saveComicProgress(comicId, { chapter_id: p.chapterId, page_index: p.index, finished: p.finished })
      .then(() => {
        queryClient.invalidateQueries({ queryKey: ['comics-continue'] });
      })
      .catch(() => {});
  }, [client, comicId, queryClient]);

  React.useEffect(
    () => () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
      flushSave();
    },
    [flushSave],
  );

  const prefetched = React.useRef(new Set<string>());
  const onViewable = React.useRef(({ viewableItems }: { viewableItems: ViewToken<Item>[] }) => {
    const idx = viewableItems.map((v) => v.index).filter((i): i is number => typeof i === 'number');
    if (idx.length) {
      const lo = Math.min(...idx);
      const hi = Math.max(...idx);
      setVisibleRange((prev) => (prev[0] === lo && prev[1] === hi ? prev : [lo, hi]));
    }
    const pages = viewableItems.map((v) => v.item).filter((i): i is Extract<Item, { kind: 'page' }> => i?.kind === 'page');
    if (!pages.length) return;
    const top = pages[0];
    setCurrent({ chapter: top.chapter, index: top.index });
    const lastVisible = pages[pages.length - 1];
    const finished =
      !lastVisible.chapter.next_chapter_id && lastVisible.index === lastVisible.chapter.pages.length - 1;
    pendingSave.current = { chapterId: top.chapter.chapter_id, index: top.index, finished };
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => flushSaveRef.current(), SAVE_DEBOUNCE_MS);
    // Kolejne strony do pamieci podrecznej, zanim do nich dojdziemy.
    const ahead = lastVisible.chapter.pages
      .slice(lastVisible.index + 1, lastVisible.index + 1 + PREFETCH_AHEAD)
      .filter((u) => !prefetched.current.has(u));
    if (ahead.length) {
      ahead.forEach((u) => prefetched.current.add(u));
      Image.prefetch(ahead, 'disk').catch(() => {});
    }
  }).current;
  const flushSaveRef = React.useRef(flushSave);
  flushSaveRef.current = flushSave;

  const setAspect = React.useCallback((url: string, aspect: number) => {
    setAspects((prev) => (prev[url] && Math.abs(prev[url] - aspect) < 0.01 ? prev : { ...prev, [url]: aspect }));
  }, []);

  // ------------------------------------------------------------ widok

  if (error) {
    return (
      <View style={[styles.center, { paddingTop: insets.top }]}>
        <Text style={styles.errorText}>{error}</Text>
        <Pressable style={styles.btn} onPress={loadFirst}>
          <Text style={styles.btnText}>Retry</Text>
        </Pressable>
        <Pressable style={[styles.btn, styles.btnGhost]} onPress={() => navigation.goBack()}>
          <Text style={styles.btnText}>Back</Text>
        </Pressable>
      </View>
    );
  }
  if (!chapters.length) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.fg} />
      </View>
    );
  }

  const cur = current ?? { chapter: chapters[0], index: Math.min(skipFirst, chapters[0].pages.length - 1) };

  return (
    <View style={styles.container}>
      <StatusBar hidden={!overlay} style="light" />
      <FlatList
        data={items}
        keyExtractor={(i) => i.key}
        extraData={visibleRange}
        renderItem={({ item, index }) => {
          if (item.kind === 'chapter') {
            return (
              <View style={styles.chapterBreak}>
                <Text style={styles.chapterBreakText}>
                  Chapter {item.chapter.position + 1}
                </Text>
              </View>
            );
          }
          if (item.kind === 'earlier') {
            return (
              <Pressable style={styles.earlier} onPress={() => setSkipFirst(0)}>
                <Text style={styles.earlierText}>
                  Show {item.hidden} earlier {item.hidden === 1 ? 'page' : 'pages'}
                </Text>
              </Pressable>
            );
          }
          return (
            <ComicPage
              url={item.url}
              width={width}
              aspect={aspects[item.url]}
              animate={index >= visibleRange[0] - ANIMATE_RADIUS && index <= visibleRange[1] + ANIMATE_RADIUS}
              onAspect={setAspect}
              onPress={() => setOverlay((v) => !v)}
            />
          );
        }}
        onViewableItemsChanged={onViewable}
        viewabilityConfig={{ itemVisiblePercentThreshold: 40 }}
        onEndReached={loadNext}
        onEndReachedThreshold={2}
        initialNumToRender={3}
        maxToRenderPerBatch={3}
        windowSize={5}
        // expo-image blankuje odpiete obrazki przy removeClippedSubviews (jak miniatury scen).
        removeClippedSubviews={false}
        ListFooterComponent={
          last?.next_chapter_id ? (
            <View style={styles.footer}>
              {nextError ? (
                <Pressable style={styles.btn} onPress={loadNext}>
                  <Text style={styles.btnText}>Next chapter failed, retry</Text>
                </Pressable>
              ) : (
                <ActivityIndicator color={theme.fg} />
              )}
            </View>
          ) : (
            <View style={styles.footer}>
              <Text style={styles.endText}>The end</Text>
              <Pressable style={styles.btn} onPress={() => navigation.goBack()}>
                <Text style={styles.btnText}>Back to comic</Text>
              </Pressable>
            </View>
          )
        }
      />
      {overlay ? (
        <View style={[styles.topBar, { paddingTop: insets.top + 6 }]}>
          <Pressable hitSlop={10} onPress={() => navigation.goBack()} style={styles.backBtn}>
            <MaterialCommunityIcons name="arrow-left" size={24} color={theme.fg} />
          </Pressable>
          <View style={{ flex: 1 }}>
            <Text style={styles.topTitle} numberOfLines={1}>
              Chapter {cur.chapter.position + 1}
            </Text>
            <Text style={styles.topMeta}>
              page {cur.index + 1}/{cur.chapter.pages.length}
            </Text>
          </View>
        </View>
      ) : null}
    </View>
  );
}

const ComicPage = React.memo(function ComicPage({
  url,
  width,
  aspect,
  animate,
  onAspect,
  onPress,
}: {
  url: string;
  width: number;
  aspect: number | undefined;
  animate: boolean;
  onAspect: (url: string, aspect: number) => void;
  onPress: () => void;
}) {
  const [failed, setFailed] = React.useState(false);
  const [attempt, setAttempt] = React.useState(0);
  // expo-image 2.0 czyta `autoplay` tylko przy wczytaniu obrazka; pozniejsza zmiana propsa nie
  // wlacza ani nie zatrzymuje animacji, wiec przelaczamy ja recznie.
  const ref = React.useRef<Image>(null);
  const loaded = React.useRef(false);
  React.useEffect(() => {
    if (!loaded.current) return;
    (animate ? ref.current?.startAnimating() : ref.current?.stopAnimating())?.catch(() => {});
  }, [animate]);
  const height = width * (aspect ?? DEFAULT_ASPECT);
  return (
    <Pressable onPress={onPress} style={{ width, height, backgroundColor: theme.bg }}>
      {failed ? (
        <Pressable
          style={[styles.center, { height }]}
          onPress={() => {
            setFailed(false);
            setAttempt((a) => a + 1);
          }}
        >
          <Text style={styles.errorText}>Page did not load, tap to retry</Text>
        </Pressable>
      ) : (
        <Image
          key={attempt}
          ref={ref}
          source={{ uri: url }}
          style={{ width, height }}
          contentFit="contain"
          transition={0}
          recyclingKey={url}
          autoplay={animate}
          // Bez pamieci RAM: zdekodowane strony (zwlaszcza animowane z dekoderem) zostawaly w
          // pamieci podrecznej po zjechaniu z ekranu. Z dysku wracaja szybko.
          cachePolicy="disk"
          onLoad={(e) => {
            loaded.current = true;
            const w = e.source?.width;
            const h = e.source?.height;
            if (w && h) onAspect(url, h / w);
          }}
          onError={() => setFailed(true)}
        />
      )}
    </Pressable>
  );
});

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#000' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: theme.bg, gap: 10, padding: 16 },
  errorText: { color: theme.muted, textAlign: 'center' },
  btn: { backgroundColor: theme.accent, borderRadius: 16, paddingHorizontal: 16, paddingVertical: 8 },
  btnGhost: { backgroundColor: theme.card },
  btnText: { color: theme.fg, fontWeight: '700' },
  topBar: {
    position: 'absolute',
    left: 0,
    right: 0,
    top: 0,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 12,
    paddingBottom: 10,
    backgroundColor: 'rgba(0,0,0,0.75)',
  },
  backBtn: { padding: 4 },
  topTitle: { color: theme.fg, fontSize: 14, fontWeight: '700' },
  topMeta: { color: theme.muted, fontSize: 11, fontFamily: fonts.mono },
  chapterBreak: { paddingVertical: 28, alignItems: 'center', backgroundColor: theme.bg },
  chapterBreakText: { color: theme.accentText, fontSize: 13, fontWeight: '700' },
  earlier: { paddingVertical: 18, alignItems: 'center', backgroundColor: theme.bg },
  earlierText: { color: theme.accentText, fontSize: 13 },
  footer: { paddingVertical: 32, alignItems: 'center', gap: 12, backgroundColor: theme.bg },
  endText: { color: theme.muted, fontSize: 13 },
});
