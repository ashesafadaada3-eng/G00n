// Komiksy (26.11.2026): zakladka Comics i lista tagu albo artysty (trasa ComicList).
// Siatka okladek, szukanie po tytule, sortowanie i gatunki w arkuszu, rzad "Continue reading".
import { RouteProp, useFocusEffect, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { Image } from 'expo-image';
import React from 'react';
import { ActivityIndicator, FlatList, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useClient } from '../ClientContext';
import { ComicCoverCard } from '../components/ComicCoverCard';
import { useAutoHideOnScroll, useBottomBarInset, useScrollTopListener } from '../lib/bottomBar';
import { usePersistedState } from '../lib/persistedState';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import type { ComicCard, ComicSort, ComicTagCount } from '../types';
import {
  BottomSheet,
  IconButton,
  SCREEN_PAD_H,
  SCREEN_PAD_TOP,
  SearchInput,
  SegmentTabs,
  SettingsButton,
  Toolbar,
} from '../ui';

const PER_PAGE = 36;
const NUM_COLS = 3;
const SORTS: { key: ComicSort; label: string }[] = [
  { key: 'latest', label: 'Updated' },
  { key: 'popular', label: 'Popular' },
  { key: 'added', label: 'New' },
  { key: 'title', label: 'A-Z' },
];

type Nav = NativeStackNavigationProp<RootStackParamList>;

/** Zakladka Comics (bez parametrow) albo lista tagu/artysty (trasa ComicList). */
export function ComicsScreen({ tag, artist }: { tag?: string; artist?: string } = {}) {
  const client = useClient();
  const navigation = useNavigation<Nav>();
  const isTab = !tag && !artist;
  const [q, setQ] = React.useState('');
  const [debouncedQ, setDebouncedQ] = React.useState('');
  const [prefs, setPrefs, hydrated] = usePersistedState<{ sort: ComicSort }>('comics_prefs', { sort: 'latest' });
  const [sheetOpen, setSheetOpen] = React.useState(false);
  const listRef = React.useRef<FlatList<ComicCard>>(null);
  useScrollTopListener(
    React.useCallback(() => listRef.current?.scrollToOffset({ offset: 0, animated: true }), []),
  );
  const bottomInset = useBottomBarInset();
  const onListScroll = useAutoHideOnScroll();

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 350);
    return () => clearTimeout(t);
  }, [q]);

  const query = useInfiniteQuery({
    enabled: hydrated,
    queryKey: ['comics', debouncedQ, prefs.sort, tag ?? null, artist ?? null],
    queryFn: ({ pageParam = 1 }) =>
      client.listComics({
        q: debouncedQ || undefined,
        sort: prefs.sort,
        tag,
        artist,
        page: pageParam,
        per_page: PER_PAGE,
      }),
    initialPageParam: 1,
    getNextPageParam: (last) => {
      if (!last) return undefined;
      return last.page * last.per_page < last.total ? last.page + 1 : undefined;
    },
  });

  const continueQuery = useQuery({
    enabled: isTab,
    queryKey: ['comics-continue'],
    queryFn: () => client.continueComics(20),
  });
  // Po powrocie z czytnika rzad "Continue reading" ma pokazac nowa strone.
  useFocusEffect(
    React.useCallback(() => {
      if (isTab) continueQuery.refetch();
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [isTab]),
  );

  const items = query.data?.pages.flatMap((p) => p.items) ?? [];
  const total = query.data?.pages[0]?.total ?? 0;
  const reading = isTab && !debouncedQ ? continueQuery.data ?? [] : [];

  const open = (c: ComicCard) => navigation.navigate('ComicDetail', { id: c.id });

  return (
    <View style={[styles.container, !isTab && { paddingTop: 8 }]}>
      <Toolbar>
        <SearchInput
          placeholder={isTab ? 'search comics' : 'search in this list'}
          value={q}
          onChangeText={setQ}
          autoCorrect={false}
          returnKeyType="search"
        />
        <IconButton
          icon="tune-variant"
          accessibilityLabel="Sort and genres"
          active={prefs.sort !== 'latest'}
          onPress={() => setSheetOpen(true)}
        />
        {isTab ? <SettingsButton /> : null}
      </Toolbar>

      <ComicsSheet
        visible={sheetOpen}
        sort={prefs.sort}
        onSort={(sort) => setPrefs({ sort })}
        onClose={() => setSheetOpen(false)}
        onTag={(t) => {
          setSheetOpen(false);
          navigation.navigate('ComicList', { tag: t.slug, name: t.name });
        }}
      />

      {query.isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {query.error instanceof Error && <Text style={styles.error}>{query.error.message}</Text>}

      <FlatList
        ref={listRef}
        data={items}
        numColumns={NUM_COLS}
        onScroll={isTab ? onListScroll : undefined}
        scrollEventThrottle={16}
        keyExtractor={(c) => c.id}
        removeClippedSubviews={false}
        columnWrapperStyle={{ gap: 8 }}
        renderItem={({ item }) => <ComicCoverCard comic={item} onPress={() => open(item)} />}
        refreshing={query.isRefetching}
        onRefresh={() => {
          query.refetch();
          if (isTab) continueQuery.refetch();
        }}
        ListHeaderComponent={
          <>
            {reading.length > 0 ? (
              <View style={styles.readingWrap}>
                <Text style={styles.sectionTitle}>Continue reading</Text>
                <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
                  {reading.map((c) => (
                    <ContinueCard
                      key={c.id}
                      comic={c}
                      onPress={() =>
                        c.progress?.chapter_id
                          ? navigation.navigate('ComicReader', {
                              comicId: c.id,
                              chapterId: c.progress.chapter_id,
                              page: c.progress.page_index,
                            })
                          : open(c)
                      }
                    />
                  ))}
                </ScrollView>
              </View>
            ) : null}
            {total > 0 ? <Text style={styles.subtitle}>{total} comics</Text> : null}
          </>
        }
        ListEmptyComponent={!query.isLoading ? <Text style={styles.muted}>no comics</Text> : null}
        contentContainerStyle={{ paddingBottom: isTab ? bottomInset : 24 }}
        onEndReached={() => {
          if (query.hasNextPage && !query.isFetchingNextPage) query.fetchNextPage();
        }}
        onEndReachedThreshold={0.4}
        ListFooterComponent={
          query.isFetchingNextPage ? <ActivityIndicator color={theme.fg} style={{ margin: 16 }} /> : null
        }
      />
    </View>
  );
}

/** Trasa ComicList: komiksy jednego tagu (gatunek, parodia, postac) albo artysty. */
export function ComicListScreen() {
  const route = useRoute<RouteProp<RootStackParamList, 'ComicList'>>();
  const navigation = useNavigation<Nav>();
  const { tag, artist, name } = route.params;
  React.useLayoutEffect(() => {
    navigation.setOptions({ title: name });
  }, [navigation, name]);
  return <ComicsScreen tag={tag} artist={artist} />;
}

function ContinueCard({ comic, onPress }: { comic: ComicCard; onPress: () => void }) {
  const p = comic.progress;
  return (
    <Pressable style={styles.contCard} onPress={onPress}>
      {comic.cover_url ? (
        <Image source={{ uri: comic.cover_url }} style={styles.contCover} contentFit="cover" />
      ) : (
        <View style={[styles.contCover, { backgroundColor: theme.card }]} />
      )}
      <Text style={styles.contTitle} numberOfLines={1}>
        {comic.title}
      </Text>
      {p ? (
        <Text style={styles.contMeta}>
          ch {(p.chapter_position ?? 0) + 1}/{comic.chapter_count} · p {p.page_index + 1}
        </Text>
      ) : null}
    </Pressable>
  );
}

function ComicsSheet({
  visible,
  sort,
  onSort,
  onClose,
  onTag,
}: {
  visible: boolean;
  sort: ComicSort;
  onSort: (s: ComicSort) => void;
  onClose: () => void;
  onTag: (t: ComicTagCount) => void;
}) {
  const client = useClient();
  const genres = useQuery({
    enabled: visible,
    queryKey: ['comic-tags', 'genre'],
    queryFn: () => client.comicTags('genre', 80),
    staleTime: 10 * 60_000,
  });
  const parodies = useQuery({
    enabled: visible,
    queryKey: ['comic-tags', 'parody'],
    queryFn: () => client.comicTags('parody', 40),
    staleTime: 10 * 60_000,
  });
  return (
    <BottomSheet visible={visible} onRequestClose={onClose} title="Comics">
      <Text style={styles.sheetLabel}>Sort</Text>
      <SegmentTabs tabs={SORTS} value={sort} onChange={onSort} />
      <Text style={styles.sheetLabel}>Genres</Text>
      <TagChips items={genres.data} loading={genres.isLoading} onPress={onTag} />
      <Text style={styles.sheetLabel}>Parodies</Text>
      <TagChips items={parodies.data} loading={parodies.isLoading} onPress={onTag} />
    </BottomSheet>
  );
}

function TagChips({
  items,
  loading,
  onPress,
}: {
  items: ComicTagCount[] | undefined;
  loading: boolean;
  onPress: (t: ComicTagCount) => void;
}) {
  if (loading) return <ActivityIndicator color={theme.fg} style={{ marginVertical: 8 }} />;
  return (
    <View style={styles.chipRow}>
      {(items ?? []).map((t) => (
        <Pressable key={t.slug} style={styles.chip} onPress={() => onPress(t)}>
          <Text style={styles.chipText}>
            {t.name} <Text style={styles.chipCount}>{t.count}</Text>
          </Text>
        </Pressable>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: SCREEN_PAD_H, paddingTop: SCREEN_PAD_TOP },
  subtitle: { color: theme.muted, fontSize: 12, paddingHorizontal: 4, paddingTop: 6, paddingBottom: 8 },
  sectionTitle: { color: theme.fg, fontSize: 13, fontFamily: fonts.display, marginBottom: 6 },
  error: { color: theme.bad, padding: 12 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 24 },
  readingWrap: { paddingTop: 8, paddingBottom: 4 },
  contCard: { width: 92 },
  contCover: { width: 92, height: 130, borderRadius: 6, borderWidth: 1, borderColor: theme.border },
  contTitle: { color: theme.fg, fontSize: 11, marginTop: 4 },
  contMeta: { color: theme.accentText, fontSize: 10, fontFamily: fonts.mono },
  sheetLabel: { color: theme.muted, fontSize: 12, marginTop: 14, marginBottom: 6, textTransform: 'uppercase', letterSpacing: 0.6 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  chip: {
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  chipText: { color: theme.fg, fontSize: 12 },
  chipCount: { color: theme.muted, fontSize: 11 },
});
