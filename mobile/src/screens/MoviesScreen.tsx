// Lista filmów (paradisehill + mirrory). Grid plakatów + tytuł/rok/studio.
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useInfiniteQuery } from '@tanstack/react-query';
import React from 'react';
import {
  ActivityIndicator,
  AppState,
  AppStateStatus,
  FlatList,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useClient } from '../ClientContext';
import {
  DEFAULT_MOVIE_FILTERS,
  isDefaultFilters,
  MovieFilters,
  MovieFiltersSheet,
} from '../components/MovieFiltersSheet';
import { useAutoHideOnScroll, useBottomBarInset, useScrollTopListener } from '../lib/bottomBar';
import { usePersistedState } from '../lib/persistedState';
import { MoviePosterCard } from '../components/MoviePosterCard';
import { SHORT_MOVIE_SEC, ShortClipsBar } from '../components/ShortClipsBar';
import type { MovieOut } from '../types';
import { getLastSeen, markSeen } from '../lib/seenStore';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import { IconButton, SCREEN_PAD_H, SCREEN_PAD_TOP, SearchInput, SettingsButton, Toolbar } from '../ui';

const PER_PAGE = 30;
// 3 kolumny, plakaty 2:3 mieszczą się dobrze i widać 50% więcej filmów na ekran
// (user-report 0200956f: lepiej wykorzystać przestrzeń). Karta ma flex:1, skaluje się.
const NUM_COLS = 3;

export function MoviesScreen() {
  const client = useClient();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Scenes'>>();
  const [q, setQ] = React.useState('');
  const [debouncedQ, setDebouncedQ] = React.useState('');
  // Filtry zapamietywane miedzy sesjami (prosba z apki 2026-09-02), osobny klucz od
  // sekcji scen.
  const [filters, setFilters, filtersHydrated] = usePersistedState<MovieFilters>(
    'filters_movies',
    DEFAULT_MOVIE_FILTERS,
  );
  const [filtersOpen, setFiltersOpen] = React.useState(false);
  // Pojedyncze sceny (ponizej 40 min) ukryte, dopoki user ich nie odslonil; przy szukaniu
  // po tytule widac wszystko, zeby szukany film nie znikal.
  const [showShort, setShowShort] = React.useState(false);
  const listRef = React.useRef<FlatList<MovieOut>>(null);
  useScrollTopListener(
    React.useCallback(() => listRef.current?.scrollToOffset({ offset: 0, animated: true }), []),
  );
  const bottomInset = useBottomBarInset();
  const onListScroll = useAutoHideOnScroll();
  // seenSince: ISO timestamp ostatniego "kompletnie obejrzanej listy". Movies
  // z created_at > seenSince mają NEW badge. Ładujemy z SecureStore raz
  // przy mount; aktualizujemy gdy app idzie do tła (user widzi NEW przez
  // całą sesję, dopiero next session wymaga rotacji).
  const [seenSince, setSeenSince] = React.useState<string | null>(null);

  React.useEffect(() => {
    let mounted = true;
    getLastSeen('movies').then((v) => {
      if (mounted) setSeenSince(v);
    });
    return () => {
      mounted = false;
    };
  }, []);

  React.useEffect(() => {
    const sub = AppState.addEventListener('change', (next: AppStateStatus) => {
      if (next === 'background' || next === 'inactive') {
        markSeen('movies').catch(() => {});
      }
    });
    return () => sub.remove();
  }, []);

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 350);
    return () => clearTimeout(t);
  }, [q]);
  const hideShort = !showShort && !debouncedQ;

  const {
    data,
    isLoading,
    error,
    refetch,
    isRefetching,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    enabled: filtersHydrated,
    queryKey: ['movies', debouncedQ, filters, hideShort],
    queryFn: ({ pageParam = 1 }) =>
      client.listMovies({
        q: debouncedQ || undefined,
        hide_short_sec: hideShort ? SHORT_MOVIE_SEC : undefined,
        // Sortowanie po ocenie zniknelo 27.11.2026; zapisany wybor wraca do domyslnego.
        sort: filters.sort === 'rating' ? 'created_at' : filters.sort,
        year_from: filters.year_from ?? undefined,
        year_to: filters.year_to ?? undefined,
        has_playback: filters.has_playback || undefined,
        tags: filters.tag_slugs.length ? filters.tag_slugs : undefined,
        studio_slugs: filters.studio_slugs.length ? filters.studio_slugs : undefined,
        performer_ids: filters.performer_ids.length ? filters.performer_ids : undefined,
        page: pageParam,
        per_page: PER_PAGE,
      }),
    initialPageParam: 1,
    getNextPageParam: (last) => {
      // Defensywa: react-query potrafi zawolac to z niepelna strona, gdy fetch padl
      // w polowie. Bez tego leci TypeError zamiast zwyklego konca paginacji (GOON-4N).
      if (!last) return undefined;
      const loaded = last.page * last.per_page;
      return loaded < last.total ? last.page + 1 : undefined;
    },
  });

  const items = data?.pages.flatMap((p) => p.items) ?? [];
  const total = data?.pages[0]?.total ?? 0;
  const hiddenShort = data?.pages[0]?.hidden_short ?? 0;

  return (
    <View style={styles.container}>
      <Toolbar>
        <SearchInput
          placeholder="search movies"
          value={q}
          onChangeText={setQ}
          autoCorrect={false}
          returnKeyType="search"
        />
        <IconButton
          icon="filter-variant"
          accessibilityLabel="Filters"
          active={!isDefaultFilters(filters)}
          badge={isDefaultFilters(filters) ? 0 : 1}
          onPress={() => setFiltersOpen(true)}
        />
        <SettingsButton />
      </Toolbar>
      <MovieFiltersSheet
        visible={filtersOpen}
        value={filters}
        onChange={setFilters}
        onClose={() => setFiltersOpen(false)}
      />

      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      <FlatList
        ref={listRef}
        data={items}
        numColumns={NUM_COLS}
        onScroll={onListScroll}
        scrollEventThrottle={16}
        keyExtractor={(m) => m.id}
        // Android removeClippedSubviews=true blankuje plakaty po scrollu (expo-image
        // nie re-renderuje odpiętych), ten sam bug co "znikające miniaturki" scen.
        removeClippedSubviews={false}
        renderItem={({ item }) => (
          <MoviePosterCard
            movie={item}
            isNew={!!(item.created_at && seenSince && item.created_at > seenSince)}
            onPress={() => navigation.navigate('MovieDetail', { id: item.id })}
          />
        )}
        refreshing={isRefetching}
        onRefresh={refetch}
        ListHeaderComponent={
          <>
            {total > 0 ? <Text style={styles.subtitle}>{total} films</Text> : null}
            {hideShort ? (
              <ShortClipsBar
                hidden={hiddenShort}
                onShow={() => setShowShort(true)}
                what={['single scene', 'single scenes']}
                minutes={SHORT_MOVIE_SEC / 60}
              />
            ) : null}
          </>
        }
        ListEmptyComponent={!isLoading ? <Text style={styles.muted}>no movies</Text> : null}
        contentContainerStyle={{ paddingBottom: bottomInset }}
        columnWrapperStyle={{ gap: 8 }}
        onEndReached={() => {
          if (hasNextPage && !isFetchingNextPage) fetchNextPage();
        }}
        onEndReachedThreshold={0.3}
        ListFooterComponent={
          isFetchingNextPage ? <ActivityIndicator color={theme.fg} style={{ margin: 16 }} /> : null
        }
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: SCREEN_PAD_H, paddingTop: SCREEN_PAD_TOP },
  subtitle: { color: theme.muted, fontSize: 12, paddingHorizontal: 4, paddingTop: 6, paddingBottom: 8 },
  error: { color: theme.bad, padding: 12 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 24 },
});
