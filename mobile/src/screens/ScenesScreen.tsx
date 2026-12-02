import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React, { useState } from 'react';
import {
  Alert,
  FlatList,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import {
  BottomSheet,
  IconButton,
  SCREEN_PAD_H,
  SCREEN_PAD_TOP,
  SearchInput,
  SettingsButton,
  Toolbar,
} from '../ui';
import { useAutoHideOnScroll, useBottomBarInset, useScrollTopListener } from '../lib/bottomBar';
import { SceneTile, sceneGridProps } from '../components/SceneTile';
import { SceneGridSkeleton } from '../components/SceneGridSkeleton';
import { TileLayoutSheet } from '../components/TileLayoutSheet';
import { useTip } from '../lib/tips';
import { WATCH_LATER_KEY } from '../lib/watchLater';
import { Thumb } from '../components/Thumb';
import { useClient } from '../ClientContext';
import { usePreferences } from '../PreferencesContext';
import { fonts, theme } from '../theme';
import type { RootStackParamList } from '../navigation';
import type { SceneOut } from '../types';
import { DEFAULT_FILTER, FilterState, newSeed, ScenesFilterModal } from './ScenesFilterModal';
import { usePersistedState } from '../lib/persistedState';
import { PagedFooter, usePagedScenes } from '../lib/usePagedScenes';

export function ScenesScreen({
  vertical,
}: {
  /** Wertykał zakładki ('jav' albo 'animation'). Brak → główny feed, z którego backend
   *  odcina wertykały. HomeScreen renderuje ten ekran bez nawigacji (zakładki to stan
   *  lokalny, nie osobne trasy), więc wertykał przychodzi propsem. */
  vertical?: string;
} = {}) {
  const client = useClient();
  const { gridColumns } = usePreferences();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Scenes'>>();
  // Animacja NIE MA obsady i to nie brak danych, tylko wlasciwosc tresci: dla postaci
  // rysowanych nie istnieje kanon, wiec zaden scraper nie ma czego przypisac (0 performerow
  // na 12 698 scen, pomiar 2026-08-14). Przycisk prowadzilby do gwarantowanie pustej listy.
  const hasCast = vertical !== 'animation';
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  // Filtry zapamietywane osobno dla kazdej sekcji (Scenes, JAV, Anime), prosba z apki
  // 2026-09-02. Do wczytania zapytanie czeka, zeby nie strzelac raz z domyslnymi i raz
  // z zapisanymi.
  const [filter, setFilter, filterHydrated] = usePersistedState<FilterState>(
    `filters_${vertical ?? 'scenes'}`,
    DEFAULT_FILTER,
  );
  const [filterOpen, setFilterOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [tileSheetOpen, setTileSheetOpen] = useState(false);
  // Podpowiedzi przy pierwszym wejsciu (lib/tips.tsx).
  const firstTileRef = React.useRef<View>(null);
  const filterBtnRef = React.useRef<View>(null);
  const moreBtnRef = React.useRef<View>(null);
  const newFavorites = useNewFavoritesCount();
  // Licznik przy "Watch later" w menu More: pobierany dopiero po otwarciu menu, a ta sama
  // odpowiedz od razu wypelnia ekran listy.
  const watchLater = useQuery({
    queryKey: WATCH_LATER_KEY,
    queryFn: () => client.listWatchLater(),
    enabled: moreOpen,
    staleTime: 30_000,
  });
  const laterCount = (watchLater.data?.scenes.length ?? 0) + (watchLater.data?.movies.length ?? 0);
  const [searchFocused, setSearchFocused] = useState(false);
  // Seed losowej kolejnosci: staly w obrebie listy (paginacja spójna), nowy przy
  // pull-to-refresh, zeby odswiezenie dalo nowe rozdanie.
  const [seed, setSeed] = useState(() => newSeed());
  const listRef = React.useRef<FlatList<SceneOut>>(null);
  useScrollTopListener(
    React.useCallback(() => listRef.current?.scrollToOffset({ offset: 0, animated: true }), []),
  );
  const bottomInset = useBottomBarInset();
  const onListScroll = useAutoHideOnScroll();

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 350);
    return () => clearTimeout(t);
  }, [q]);

  const list = usePagedScenes(
    ['scenes', debouncedQ, filter, vertical, filter.sort === 'random' ? seed : null],
    {
      q: debouncedQ || undefined,
      tags: filter.tagSlugs.length ? filter.tagSlugs : undefined,
      studio_slugs: filter.studioSlugs.length ? filter.studioSlugs : undefined,
      performer_ids: filter.performerIds.length ? filter.performerIds : undefined,
      has_playback: filter.hasPlayback || undefined,
      sort: filter.sort,
      seed: filter.sort === 'random' ? seed : undefined,
      include_stubs: filter.includeStubs || undefined,
      origin: filter.origin.trim() || undefined,
      vertical,
      min_quality_p: filter.minQualityP > 0 ? filter.minQualityP : undefined,
      // 0 = "Any" → undefined → backend stosuje bazowy próg 60s. >0 podnosi minimum.
      // JAV i animacja: część źródeł nie podaje długości (javflix, hentaigasm,
      // hentaiplay) → NULL >= 60 = false wycięłoby całą sekcję. Explicit 0 wyłącza próg,
      // ale tylko domyślny: minimum ustawione w filtrze idzie dalej, wcześniej sekcje
      // wertykalne je ignorowały (zgłoszenie b9ffd9cb).
      min_duration_sec:
        filter.minDurationSec > 0 ? filter.minDurationSec : vertical ? 0 : undefined,
    },
    { enabled: filterHydrated },
  );
  const { items, isLoading, error, refetch, isRefetching } = list;
  useTip('scenes-tile', firstTileRef, { enabled: items.length > 0 });
  useTip('scenes-filter', filterBtnRef);
  useTip('scenes-more', moreBtnRef);

  const activeCount =
    filter.tagSlugs.length +
    filter.studioSlugs.length +
    filter.performerIds.length +
    (filter.hasPlayback !== DEFAULT_FILTER.hasPlayback ? 1 : 0) +
    (filter.origin.trim() ? 1 : 0) +
    (filter.sort !== DEFAULT_FILTER.sort ? 1 : 0) +
    (filter.minDurationSec > 0 ? 1 : 0) +
    (filter.minQualityP > 0 ? 1 : 0) +
    (filter.includeStubs ? 1 : 0);

  // Saved searches, zapisane słowa kluczowe (user-report mobilism).
  const queryClient = useQueryClient();
  const savedQuery = useQuery({
    queryKey: ['saved-searches'],
    queryFn: () => client.listSavedSearches(),
  });
  const saved = savedQuery.data ?? [];
  const addSaved = useMutation({
    mutationFn: (query: string) => client.addSavedSearch(query),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['saved-searches'] }),
  });
  const removeSaved = useMutation({
    mutationFn: (id: string) => client.removeSavedSearch(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['saved-searches'] }),
  });
  const applySaved = (query: string) => {
    setQ(query);
    setDebouncedQ(query); // natychmiast, bez czekania na debounce
  };
  const alreadySaved = saved.some((s) => s.query === q.trim());

  return (
    <View style={styles.container}>
      <Toolbar>
        <SearchInput
          value={q}
          onChangeText={setQ}
          placeholder="search title…"
          onFocus={() => setSearchFocused(true)}
          onBlur={() => setSearchFocused(false)}
        />
        <View ref={filterBtnRef} collapsable={false}>
          <IconButton
            icon="filter-variant"
            accessibilityLabel="Filters"
            active={activeCount > 0}
            badge={activeCount}
            onPress={() => setFilterOpen(true)}
          />
        </View>
        {/* Performers, Tags i Favorites w arkuszu "More" (audyt UI 2026-10-15): piec ikon
            44 px w jednym wierszu zostawialo polu ~58 px na telefonie 360 dp. Licznik
            nowych ulubionych przechodzi na przycisk More, zeby nie zniknal z widoku. */}
        <View ref={moreBtnRef} collapsable={false}>
          <IconButton
            icon="dots-vertical"
            accessibilityLabel="More"
            active={newFavorites > 0}
            badge={newFavorites}
            onPress={() => setMoreOpen(true)}
          />
        </View>
        <SettingsButton />
      </Toolbar>

      <BottomSheet visible={moreOpen} onRequestClose={() => setMoreOpen(false)}>
        {hasCast ? (
          <MoreRow
            icon="account-group-outline"
            label="Performers"
            onPress={() => {
              setMoreOpen(false);
              navigation.navigate('Performers', vertical ? { vertical } : undefined);
            }}
          />
        ) : null}
        <MoreRow
          icon="tag-multiple-outline"
          label="Tags"
          onPress={() => {
            setMoreOpen(false);
            navigation.navigate('Tags', vertical ? { vertical } : undefined);
          }}
        />
        <MoreRow
          icon={newFavorites > 0 ? 'star' : 'star-outline'}
          label="Favorites"
          detail={newFavorites > 0 ? `${newFavorites} new` : undefined}
          onPress={() => {
            setMoreOpen(false);
            navigation.navigate('Favorites');
          }}
        />
        <MoreRow
          icon="clock-outline"
          label="Watch later"
          detail={laterCount > 0 ? `${laterCount} saved` : undefined}
          onPress={() => {
            setMoreOpen(false);
            navigation.navigate('WatchLater');
          }}
        />
        <MoreRow
          icon="view-grid-outline"
          label="Tile layout"
          onPress={() => {
            setMoreOpen(false);
            setTileSheetOpen(true);
          }}
        />
      </BottomSheet>
      <TileLayoutSheet visible={tileSheetOpen} onClose={() => setTileSheetOpen(false)} />

      {/* Zapisane wyszukiwania i „Save" tylko podczas pisania: na co dzien ten wiersz
          zabieral miejsce kafelkom (uwaga 2026-09-07). */}
      {(searchFocused || q.trim().length > 0) && (saved.length > 0 || q.trim().length > 0) ? (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          style={styles.savedRow}
          contentContainerStyle={styles.savedRowContent}
          keyboardShouldPersistTaps="handled"
        >
          {q.trim().length > 0 ? (
            <Pressable
              style={[styles.savedChip, alreadySaved && styles.savedChipActive]}
              onPress={() => {
                const v = q.trim();
                if (v && !alreadySaved) addSaved.mutate(v);
              }}
            >
              <Text style={[styles.savedChipText, alreadySaved && styles.savedChipTextActive]}>
                {alreadySaved ? '★ Saved' : '☆ Save this search'}
              </Text>
            </Pressable>
          ) : null}
          {saved.map((s) => {
            const active = debouncedQ === s.query;
            return (
              <Pressable
                key={s.id}
                style={[styles.savedChip, active && styles.savedChipActive]}
                onPress={() => applySaved(s.query)}
                onLongPress={() =>
                  Alert.alert('Remove saved search', `Remove "${s.query}"?`, [
                    { text: 'Cancel', style: 'cancel' },
                    {
                      text: 'Remove',
                      style: 'destructive',
                      onPress: () => removeSaved.mutate(s.id),
                    },
                  ])
                }
              >
                <Text
                  style={[styles.savedChipText, active && styles.savedChipTextActive]}
                  numberOfLines={1}
                >
                  {s.query}
                </Text>
              </Pressable>
            );
          })}
        </ScrollView>
      ) : null}

      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      {isLoading ? (
        <SceneGridSkeleton count={8} />
      ) : (
      <FlatList
        ref={listRef}
        {...sceneGridProps(gridColumns)}
        data={items}
        onScroll={onListScroll}
        scrollEventThrottle={16}
        keyExtractor={(s) => s.id}
        // removeClippedSubviews + okno renderowania (windowSize itd.) idą z sceneGridProps
        // patrz SceneTile. Perf bug-report 5b7ca1e1 (jank/obciążenie przy długim scrollu).
        renderItem={({ item, index }) =>
          // Pierwszy kafelek w ramce z refem: na niego wskazuje podpowiedz 'scenes-tile'.
          index === 0 ? (
            <View ref={firstTileRef} collapsable={false} style={styles.firstTile}>
              <SceneTile scene={item} />
            </View>
          ) : (
            <SceneTile scene={item} />
          )
        }
        ListHeaderComponent={!debouncedQ && activeCount === 0 ? <ContinueWatchingRail /> : null}
        refreshing={isRefetching}
        onRefresh={() => {
          if (filter.sort === 'random') setSeed(newSeed());
          else refetch();
        }}
        onEndReached={list.loadMore}
        onEndReachedThreshold={0.5}
        ListFooterComponent={<PagedFooter list={list} />}
        ListEmptyComponent={
          // Pusta lista przy filtrach wygladala jak awaria (zgloszenie 898e21f5: trzy tagi,
          // a scena musi miec wszystkie naraz, takich bylo 0).
          activeCount > 0 ? (
            <View style={styles.emptyFiltered}>
              <Text style={[styles.muted, styles.emptyFilteredText]}>
                {filter.tagSlugs.length > 1
                  ? `No scenes have all ${filter.tagSlugs.length} selected tags. Remove one or reset the filters.`
                  : 'No scenes match these filters.'}
              </Text>
              <Pressable onPress={() => setFilter(DEFAULT_FILTER)} style={styles.emptyReset} hitSlop={8}>
                <Text style={styles.emptyResetText}>Reset filters</Text>
              </Pressable>
            </View>
          ) : (
            <Text style={styles.muted}>no scenes</Text>
          )
        }
        contentContainerStyle={{ paddingBottom: bottomInset }}
      />
      )}

      <ScenesFilterModal
        visible={filterOpen}
        initial={filter}
        vertical={vertical}
        onApply={(next) => {
          setFilter(next);
          setFilterOpen(false);
        }}
        onClose={() => setFilterOpen(false)}
      />
    </View>
  );
}

function ContinueWatchingRail() {
  const client = useClient();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Scenes'>>();
  const { data } = useQuery({
    queryKey: ['watch-recent'],
    queryFn: () => client.listRecentWatch(10),
    staleTime: 30_000,
  });
  const items = data?.items ?? [];
  if (items.length === 0) return null;

  return (
    <View style={styles.rail}>
      <Text style={styles.railLabel}>Continue watching</Text>
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.railContent}
      >
        {items.map((entry) => {
          const scene = entry.scene;
          const thumb = scene.playback_sources.find((s) => s.thumbnail_url)?.thumbnail_url;
          const dur = entry.duration_sec || scene.duration_sec || 0;
          const pct = dur > 0 ? Math.min(100, Math.round((entry.position_sec / dur) * 100)) : 0;
          return (
            <Pressable
              key={scene.id}
              style={styles.railItem}
              onPress={() => navigation.navigate('SceneDetail', { id: scene.id })}
            >
              <Thumb url={thumb} style={styles.railThumb} />
              {pct > 0 ? (
                <View style={styles.railProgressBg}>
                  <View style={[styles.railProgressFg, { width: `${pct}%` }]} />
                </View>
              ) : null}
              <Text style={styles.railTitle} numberOfLines={2}>
                {scene.title}
              </Text>
            </Pressable>
          );
        })}
      </ScrollView>
    </View>
  );
}

function useNewFavoritesCount(): number {
  const client = useClient();
  const { data } = useQuery({
    queryKey: ['favorites'],
    queryFn: () => client.listFavorites(),
    refetchOnWindowFocus: true,
    staleTime: 30_000,
  });
  return data?.new_total ?? 0;
}

function MoreRow({
  icon,
  label,
  detail,
  onPress,
}: {
  icon: React.ComponentProps<typeof MaterialCommunityIcons>['name'];
  label: string;
  detail?: string;
  onPress: () => void;
}) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={detail ? `${label}, ${detail}` : label}
      style={({ pressed }) => [styles.moreRow, pressed && { opacity: 0.6 }]}
    >
      <MaterialCommunityIcons name={icon} size={22} color={theme.fg} />
      <Text style={styles.moreLabel}>{label}</Text>
      {detail ? <Text style={styles.moreDetail}>{detail}</Text> : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  firstTile: { flex: 1 },
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: SCREEN_PAD_H, paddingTop: SCREEN_PAD_TOP },
  savedRow: { flexGrow: 0, marginBottom: 12 },
  savedRowContent: { gap: 8, paddingRight: 12 },
  savedChip: {
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 12,
    paddingVertical: 6,
    maxWidth: 200,
  },
  savedChipActive: { borderColor: theme.accentText, backgroundColor: `${theme.accent}1A` },
  savedChipText: { color: theme.fg, fontSize: 13 },
  savedChipTextActive: { color: theme.accentText, fontWeight: '600' },
  moreRow: { flexDirection: 'row', alignItems: 'center', gap: 14, minHeight: 52 },
  moreLabel: { flex: 1, color: theme.fg, fontFamily: fonts.medium, fontSize: 16 },
  moreDetail: { color: theme.accentText, fontFamily: fonts.medium, fontSize: 13 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 32, fontSize: 16 },
  emptyFiltered: { alignItems: 'center', paddingHorizontal: 24, gap: 16 },
  emptyFilteredText: { lineHeight: 22 },
  emptyReset: { borderColor: theme.accentText, borderWidth: 1, borderRadius: 18, paddingHorizontal: 18, paddingVertical: 8 },
  emptyResetText: { color: theme.accentText, fontFamily: fonts.medium, fontSize: 15 },
  error: { color: theme.bad, padding: 16 },

  // Continue watching rail
  rail: { marginBottom: 16 },
  railLabel: {
    color: theme.muted,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 1.2,
    fontWeight: '700',
    marginBottom: 8,
    paddingLeft: 2,
  },
  railContent: { gap: 10, paddingRight: 8 },
  railItem: { width: 160 },
  railThumb: {
    width: 160,
    height: 90,
    borderRadius: 8,
    backgroundColor: theme.bgElevated,
  },
  railProgressBg: {
    height: 3,
    backgroundColor: theme.bgElevated,
    borderRadius: 2,
    marginTop: 4,
    overflow: 'hidden',
  },
  railProgressFg: { height: 3, backgroundColor: theme.accent },
  railTitle: {
    color: theme.fg,
    fontSize: 12,
    fontWeight: '600',
    marginTop: 6,
    lineHeight: 15,
  },
});
