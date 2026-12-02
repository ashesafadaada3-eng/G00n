// Lista tagów + tap → TagScenes. Domyślny order: popular (po liczbie scen desc).
// Layout: chip-grid, bo nazwy tagów są krótkie i upacking ich w listę marnuje miejsce.
//
// A-Z (2026-11-02, wzor z MyPGallery): sekcje liter i boczna lista liter po prawej, dotkniecie
// albo przeciagniecie palcem skacze do litery. Tagow z trescia jest ~175 tys., wiec bez
// wyszukiwania A-Z pokazuje tylko te z co najmniej A_Z_MIN scen (glowny feed 4392, JAV 608,
// anime 1268 przy 5), wszystkie naraz; reszte znajdzie wyszukiwarka. Lista jest plaska
// (naglowki i wiersze po 2 o stalej wysokosci), wiec skok liczy offset sam, bez czekania na
// wyrenderowanie dalekich sekcji.
import { useNavigation, useRoute } from '@react-navigation/native';
import type { RouteProp } from '@react-navigation/native';
import * as Haptics from 'expo-haptics';
import { formatCount } from '../lib/formatCount';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQuery } from '@tanstack/react-query';
import React, { useState } from 'react';
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Gesture, GestureDetector } from 'react-native-gesture-handler';
import { useClient } from '../ClientContext';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import { SearchInput, SegmentTabs, Toolbar } from '../ui';
import type { TagCount } from '../types';

type Order = 'popular' | 'name';

/** Ile scen musi miec tag, zeby trafic na liste A-Z bez wyszukiwania. */
const A_Z_MIN = 50;
const A_Z_MIN_VERTICAL = 5;
/** Strona listy A-Z (limit `per_page` na serwerze) i bezpiecznik na liczbe stron. */
const A_Z_PAGE = 5000;
const A_Z_MAX_PAGES = 10;
const LETTERS = ['#', ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'];
/** Stale wysokosci listy A-Z (getItemLayout): naglowek litery i wiersz dwoch tagow. */
const HEAD_H = 36;
const CHIP_H = 42;
const ROW_H = CHIP_H + 10;

type AzRow =
  | { kind: 'head'; key: string; letter: string }
  | { kind: 'row'; key: string; tags: TagCount[] };

/** Pierwsza litera bez akcentu (Ételle → E); cyfry i znaki pod "#". */
function letterOf(name: string): string {
  const c = name.trim().normalize('NFD').charAt(0).toUpperCase();
  return c >= 'A' && c <= 'Z' ? c : '#';
}

function buildAzRows(tags: TagCount[]): { rows: AzRow[]; offsets: number[]; headIndex: Map<string, number> } {
  const groups = new Map<string, TagCount[]>();
  for (const t of tags) {
    const l = letterOf(t.name);
    const g = groups.get(l);
    if (g) g.push(t);
    else groups.set(l, [t]);
  }
  const rows: AzRow[] = [];
  const headIndex = new Map<string, number>();
  for (const l of LETTERS) {
    const g = groups.get(l);
    if (!g) continue;
    g.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
    headIndex.set(l, rows.length);
    rows.push({ kind: 'head', key: `h-${l}`, letter: l });
    for (let i = 0; i < g.length; i += 2) rows.push({ kind: 'row', key: g[i].id, tags: g.slice(i, i + 2) });
  }
  const offsets: number[] = [];
  let y = 0;
  for (const r of rows) {
    offsets.push(y);
    y += r.kind === 'head' ? HEAD_H : ROW_H;
  }
  return { rows, offsets, headIndex };
}

export function TagsScreen() {
  const client = useClient();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'Tags'>>();
  const route = useRoute<RouteProp<RootStackParamList, 'Tags'>>();
  const vertical = route.params?.vertical;
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [order, setOrder] = useState<Order>('popular');

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 350);
    return () => clearTimeout(t);
  }, [q]);

  const az = order === 'name';
  const azMin = vertical ? A_Z_MIN_VERTICAL : A_Z_MIN;
  const azAll = az && !debouncedQ;
  const { data, isLoading, error, refetch, isRefetching } = useQuery({
    queryKey: ['tags', debouncedQ, order, vertical ?? null],
    queryFn: async () => {
      const fetchPage = (page: number) =>
        client.listTags({
          q: debouncedQ || undefined,
          order,
          page,
          // A-Z bez wyszukiwania: wszystkie tagi z progiem naraz, zeby boczne litery mialy dokad skakac.
          per_page: azAll ? A_Z_PAGE : 500,
          min_scenes: azAll ? azMin : undefined,
          vertical,
          // Tag z zerem scen prowadzi do pustego ekranu, wiec nie ma go po co pokazywac.
          // W glownym feedzie bylo takich 33 427 z 208 822, w tym cale slownictwo
          // animacji i JAV (licznik `tags.scene_count` z zalozenia pomija wertykaly).
          only_with_content: true,
        });
      const first = await fetchPage(1);
      if (!azAll) return first;
      // Jedna strona to limit serwera (5000). Gdy tagow z progiem przybedzie, koniec alfabetu
      // znikalby bez sladu, wiec dociagamy reszte do `total` (przeglad kodu 2.11.2026).
      const items = [...first.items];
      // Serwer sortuje po samej nazwie, wiec tag o tej samej nazwie moze wpasc na dwie strony.
      const seen = new Set(items.map((t) => t.id));
      for (let page = 2; seen.size < first.total && page <= A_Z_MAX_PAGES; page++) {
        const next = await fetchPage(page);
        if (next.items.length === 0) break;
        for (const t of next.items) {
          if (!seen.has(t.id)) {
            seen.add(t.id);
            items.push(t);
          }
        }
      }
      return { ...first, items };
    },
  });

  const openTag = (item: TagCount) =>
    navigation.navigate('TagScenes', { slug: item.slug, name: item.name, vertical });

  return (
    <View style={styles.container}>
      {/* Jeden wiersz (2026-09-15): pole i przełącznik sortowania obok siebie. Wcześniej
          pod nagłówkiem była druga etykieta z licznikiem, podpowiedź, pole i osobny
          wiersz Top/A-Z, czyli cztery linie przed listą. */}
      <Toolbar>
        <SearchInput value={q} onChangeText={setQ} placeholder="search tag…" />
        <SegmentTabs
          style={styles.order}
          tabs={[
            { key: 'popular', label: 'Top' },
            { key: 'name', label: 'A-Z' },
          ]}
          value={order}
          onChange={setOrder}
        />
      </Toolbar>

      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      {az ? (
        <AzTagList
          key={`az-${debouncedQ}`}
          tags={data?.items ?? []}
          isLoading={isLoading}
          footer={
            debouncedQ
              ? null
              : `Tags with at least ${azMin} scenes. Search above to find the others.`
          }
          refreshing={isRefetching}
          onRefresh={refetch}
          onOpen={openTag}
        />
      ) : (
        <FlatList
          key="top"
          data={data?.items ?? []}
          keyExtractor={(t) => t.id}
          numColumns={2}
          columnWrapperStyle={styles.gridRow}
          renderItem={({ item }) => <TagChip tag={item} onPress={() => openTag(item)} />}
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={!isLoading ? <Text style={styles.emptyText}>no tags</Text> : null}
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      )}
    </View>
  );
}

function AzTagList({
  tags,
  isLoading,
  footer,
  refreshing,
  onRefresh,
  onOpen,
}: {
  tags: TagCount[];
  isLoading: boolean;
  footer: string | null;
  refreshing: boolean;
  onRefresh: () => void;
  onOpen: (t: TagCount) => void;
}) {
  const listRef = React.useRef<FlatList<AzRow>>(null);
  const { rows, offsets, headIndex } = React.useMemo(() => buildAzRows(tags), [tags]);
  const jump = React.useCallback(
    (letter: string) => {
      const i = headIndex.get(letter);
      if (i != null) listRef.current?.scrollToOffset({ offset: offsets[i], animated: false });
    },
    [headIndex, offsets],
  );

  return (
    <View style={styles.azWrap}>
      <FlatList
        ref={listRef}
        data={rows}
        keyExtractor={(r) => r.key}
        getItemLayout={(_, index) => ({
          length: rows[index].kind === 'head' ? HEAD_H : ROW_H,
          offset: offsets[index],
          index,
        })}
        renderItem={({ item }) =>
          item.kind === 'head' ? (
            <View style={styles.azHead}>
              <Text style={styles.azHeadText}>{item.letter}</Text>
              <View style={styles.azHeadRule} />
            </View>
          ) : (
            <View style={styles.azRow}>
              {item.tags.map((t) => (
                <TagChip key={t.id} tag={t} fixed onPress={() => onOpen(t)} />
              ))}
              {item.tags.length === 1 ? <View style={{ flex: 1 }} /> : null}
            </View>
          )
        }
        initialNumToRender={20}
        windowSize={9}
        refreshing={refreshing}
        onRefresh={onRefresh}
        ListEmptyComponent={!isLoading ? <Text style={styles.emptyText}>no tags</Text> : null}
        ListFooterComponent={footer && rows.length ? <Text style={styles.azFooter}>{footer}</Text> : null}
        contentContainerStyle={{ paddingBottom: 24, paddingRight: 26 }}
      />
      {rows.length ? <LetterIndex present={headIndex} onPick={jump} /> : null}
    </View>
  );
}

/**
 * Boczna lista liter: stuknij albo przeciagnij palcem w gore i w dol. Litery bez tagow sa
 * przygaszone, palec na takiej skacze do najblizszej nastepnej. Duza litera obok palca
 * pokazuje, gdzie jestes.
 */
function LetterIndex({ present, onPick }: { present: Map<string, number>; onPick: (l: string) => void }) {
  const [height, setHeight] = React.useState(0);
  const [active, setActive] = React.useState<string | null>(null);
  const lastRef = React.useRef<string | null>(null);

  const pick = React.useCallback(
    (y: number) => {
      if (height <= 0) return;
      const i = Math.max(0, Math.min(LETTERS.length - 1, Math.floor((y / height) * LETTERS.length)));
      // Najblizsza litera z tagami w dol, a jak nie ma, w gore.
      let l: string | undefined = LETTERS.slice(i).find((x) => present.has(x));
      if (!l) l = [...LETTERS.slice(0, i)].reverse().find((x) => present.has(x));
      if (!l || l === lastRef.current) return;
      lastRef.current = l;
      setActive(l);
      Haptics.selectionAsync().catch(() => {});
      onPick(l);
    },
    [height, present, onPick],
  );

  const gesture = React.useMemo(
    () =>
      Gesture.Pan()
        .minDistance(0)
        .onBegin((e) => pick(e.y))
        .onUpdate((e) => pick(e.y))
        .onFinalize(() => {
          lastRef.current = null;
          setActive(null);
        })
        .runOnJS(true),
    [pick],
  );

  return (
    <>
      <GestureDetector gesture={gesture}>
        <View style={styles.index} onLayout={(e) => setHeight(e.nativeEvent.layout.height)} collapsable={false}>
          {LETTERS.map((l) => (
            <Text key={l} style={[styles.indexLetter, !present.has(l) && styles.indexLetterOff, active === l && styles.indexLetterOn]}>
              {l}
            </Text>
          ))}
        </View>
      </GestureDetector>
      {active ? (
        <View style={styles.bubble} pointerEvents="none">
          <Text style={styles.bubbleText}>{active}</Text>
        </View>
      ) : null}
    </>
  );
}

function TagChip({ tag, onPress, fixed }: { tag: TagCount; onPress: () => void; fixed?: boolean }) {
  return (
    <Pressable
      style={({ pressed }) => [styles.chip, fixed && styles.chipFixed, pressed && styles.chipPressed]}
      onPress={onPress}
    >
      <Text style={styles.chipName} numberOfLines={1}>
        {tag.name}
      </Text>
      <View style={styles.chipCountWrap}>
        <Text style={styles.chipCount}>{formatCount(tag.scene_count)}</Text>
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 16, paddingTop: 12 },

  order: { flex: 0, width: 124 },

  gridRow: { gap: 10, marginBottom: 10 },
  chip: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.18,
    shadowRadius: 3,
    elevation: 2,
  },
  // A-Z: stala wysokosc, bo skok do litery liczy offsety z gory (getItemLayout).
  chipFixed: { height: CHIP_H, paddingVertical: 0 },
  chipPressed: { borderColor: theme.borderFocus, backgroundColor: theme.bgElevated },
  chipName: {
    color: theme.fg,
    fontWeight: '600',
    fontSize: 14,
    flex: 1,
  },
  chipCountWrap: {
    backgroundColor: `${theme.accentSecondary}1F`,
    borderColor: `${theme.accentSecondary}55`,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 8,
    paddingVertical: 2,
    minWidth: 36,
    alignItems: 'center',
  },
  chipCount: {
    color: theme.accentSecondary,
    fontSize: 12,
    fontWeight: '700',
  },

  azWrap: { flex: 1 },
  azHead: { height: HEAD_H, flexDirection: 'row', alignItems: 'center', gap: 10 },
  azHeadText: { color: theme.accentText, fontSize: 15, fontFamily: fonts.display, minWidth: 14 },
  azHeadRule: { flex: 1, height: 1, backgroundColor: theme.border },
  azRow: { height: ROW_H, flexDirection: 'row', gap: 10, paddingBottom: 10 },
  azFooter: { color: theme.muted, fontSize: 12, textAlign: 'center', marginTop: 12 },
  // Dol nad przyciskiem zgloszen "?" (BugReportFAB), inaczej Y i Z siedzialy pod nim.
  index: {
    position: 'absolute',
    right: -8,
    top: 0,
    bottom: 84,
    width: 28,
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: 4,
  },
  indexLetter: { color: theme.accentText, fontSize: 11, fontWeight: '700' },
  indexLetterOff: { color: theme.mutedDim, opacity: 0.5 },
  indexLetterOn: { color: theme.fg },
  bubble: {
    position: 'absolute',
    alignSelf: 'center',
    top: '35%',
    width: 72,
    height: 72,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(15,15,20,0.9)',
    borderWidth: 1,
    borderColor: theme.border,
  },
  bubbleText: { color: theme.fg, fontSize: 34, fontFamily: fonts.display },

  emptyText: { color: theme.muted, textAlign: 'center', marginTop: 48, fontSize: 16 },
  error: { color: theme.bad, padding: 16 },
});
