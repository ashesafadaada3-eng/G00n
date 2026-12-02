// Lista ulubionych performerów + studiów + badge "ile nowych scen". Dwie zakładki
// na górze (Performers / Studios). Tap → odpowiedni screen scen + auto mark-seen
// (zeruje licznik). Klucz: przekazujemy `seenSince` (last_seen_at SPRZED markSeen)
// żeby PerformerScenesScreen / StudioScenesScreen mógł pokazać NEW badge na świeżych
// scenach.
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { useIsFocused, useNavigation } from '@react-navigation/native';
import * as Haptics from 'expo-haptics';
import { formatCount } from '../lib/formatCount';
import { usePersistedState } from '../lib/persistedState';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Image } from 'expo-image';
import { useClient } from '../ClientContext';
import { SceneTile, sceneGridProps } from '../components/SceneTile';
import { usePreferences } from '../PreferencesContext';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import { SegmentTabs, Toolbar } from '../ui';
import type { FavoriteMovieOut, FavoriteOut, FavoriteStudioOut, SceneOut, WatchedPerformerOut } from '../types';
import { ComicCoverCard } from '../components/ComicCoverCard';

type Tab = 'scenes' | 'performers' | 'studios' | 'movies' | 'comics';

export function FavoritesScreen() {
  const client = useClient();
  const { gridColumns } = usePreferences();
  const queryClient = useQueryClient();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'Favorites'>>();
  const [tab, setTab] = React.useState<Tab>('scenes');

  const performersQuery = useQuery({
    queryKey: ['favorites'],
    queryFn: () => client.listFavorites(),
  });

  const studiosQuery = useQuery({
    queryKey: ['favorites-studios'],
    queryFn: () => client.listFavoriteStudios(),
  });

  const moviesQuery = useQuery({
    queryKey: ['favorites-movies'],
    queryFn: () => client.listFavoriteMovies(),
  });

  const comicsQuery = useQuery({
    queryKey: ['favorites-comics'],
    queryFn: () => client.listFavoriteComics(),
  });

  const scenesQuery = useQuery({
    queryKey: ['favorites-scenes'],
    queryFn: () => client.listSceneFavorites(),
  });
  // Ile scen z kazda aktorka obejrzano na tym urzadzeniu (2026-11-02, wzor z MyPGallery):
  // podpowiedzi "Watched a lot" i licznik przy ulubionych w zakladce Performers.
  // Wszystkie, nie domyslna setka: ulubiona daleko w rankingu tez ma dostac licznik
  // (przeglad kodu 2.11.2026). Nawet aktywne urzadzenia maja ich zwykle kilkadziesiat.
  // Odrzucone podpowiedzi "Watched a lot". SecureStore ma ok. 2 KB na klucz, wiec trzymamy
  // 40 ostatnich id (zgloszenie 4bb7c5bb, 14.11.2026).
  const [suggestPrefs, setSuggestPrefs] = usePersistedState('fav_suggest_dismissed', { ids: [] as string[] });
  const dismissedSuggest = React.useMemo(() => new Set(suggestPrefs.ids), [suggestPrefs.ids]);
  const dismissSuggestion = React.useCallback(
    (id: string) => setSuggestPrefs((p) => ({ ids: [...p.ids.filter((x) => x !== id), id].slice(-40) })),
    [setSuggestPrefs],
  );
  const watchedQuery = useQuery({
    queryKey: ['watched-performers'],
    queryFn: () => client.listWatchedPerformers(2, { limit: 5000 }),
  });
  const watchedById = React.useMemo(
    () => new Map((watchedQuery.data?.items ?? []).map((w) => [w.performer_id, w.watched_count])),
    [watchedQuery.data],
  );

  const focused = useIsFocused();
  const refetchScenes = scenesQuery.refetch;
  const refetchWatched = watchedQuery.refetch;
  const refetchMovies = moviesQuery.refetch;
  // "Not watched yet" bierze sie z last_played_at, a ono zmienia sie po obejrzeniu sceny
  // gdzies indziej w apce. Przy kazdym powrocie na ekran odswiezamy, jedno lekkie zapytanie.
  // cancelRefetch:false: przy montowaniu te zapytania juz sie pobieraja (dane z cache sa
  // nieswieze), a zwykly refetch() je przerywal i wysylal od nowa, czyli kazde wejscie
  // szlo dwa razy (przeglad kodu 2.11.2026). Tak dolaczamy do trwajacego pobrania.
  React.useEffect(() => {
    if (focused) {
      refetchScenes({ cancelRefetch: false });
      refetchWatched({ cancelRefetch: false });
      refetchMovies({ cancelRefetch: false });
    }
  }, [focused, refetchScenes, refetchWatched, refetchMovies]);

  const followPerformer = useMutation({
    mutationFn: (id: string) => client.addFavorite(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['favorites'] });
      queryClient.invalidateQueries({ queryKey: ['watched-performers'] });
    },
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });

  const removeScene = useMutation({
    mutationFn: (id: string) => client.removeSceneFavorite(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites-scenes'] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });

  const removeComic = useMutation({
    mutationFn: (id: string) => client.removeFavoriteComic(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites-comics'] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });

  const removeMovie = useMutation({
    mutationFn: (id: string) => client.removeFavoriteMovie(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites-movies'] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });

  const removePerformer = useMutation({
    mutationFn: (id: string) => client.removeFavorite(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites'] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });

  const removeStudio = useMutation({
    mutationFn: (id: string) => client.removeFavoriteStudio(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites-studios'] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });

  const markPerformerSeen = (id: string) => {
    queryClient.setQueryData(['favorites'], (prev: typeof performersQuery.data) =>
      prev
        ? {
            ...prev,
            items: prev.items.map((f) =>
              f.performer_id === id ? { ...f, new_count: 0, new_scene_count: 0, new_movie_count: 0 } : f,
            ),
            new_total: Math.max(
              0,
              prev.new_total - (prev.items.find((f) => f.performer_id === id)?.new_count ?? 0),
            ),
          }
        : prev,
    );
    client.markFavoriteSeen(id).catch(() => {});
  };

  const markStudioSeen = (id: string) => {
    queryClient.setQueryData(['favorites-studios'], (prev: typeof studiosQuery.data) =>
      prev
        ? {
            ...prev,
            items: prev.items.map((f) =>
              f.studio_id === id ? { ...f, new_count: 0, new_scene_count: 0, new_movie_count: 0 } : f,
            ),
            new_total: Math.max(
              0,
              prev.new_total - (prev.items.find((f) => f.studio_id === id)?.new_count ?? 0),
            ),
          }
        : prev,
    );
    client.markFavoriteStudioSeen(id).catch(() => {});
  };

  // performers/studios mają new_total badge; scenes/movies nie (single entity).
  const activeQuery =
    tab === 'performers'
      ? performersQuery
      : tab === 'studios'
        ? studiosQuery
        : tab === 'movies'
          ? moviesQuery
          : tab === 'comics'
            ? comicsQuery
            : scenesQuery;
  const { isLoading, isRefetching, error, refetch } = activeQuery;

  return (
    <View style={styles.container}>
      {/* Jeden wiersz zakładek (2026-09-15). Wcześniej pod natywnym nagłówkiem
          "Favorites" stała druga etykieta FAVORITES z licznikiem, wiersz zakładek i
          podpowiedź, czyli cztery linie przed listą. Podpowiedź zeszła pod listę. */}
      <Toolbar>
        <SegmentTabs
          tabs={[
            { key: 'scenes', label: 'Scenes' },
            { key: 'performers', label: 'Performers', badge: performersQuery.data?.new_total ?? 0 },
            { key: 'studios', label: 'Studios', badge: studiosQuery.data?.new_total ?? 0 },
            { key: 'movies', label: 'Movies' },
            { key: 'comics', label: 'Comics' },
          ]}
          value={tab}
          onChange={setTab}
        />
      </Toolbar>

      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      {tab === 'scenes' ? (
        <FlatList
          {...sceneGridProps(gridColumns)}
          // key per tab + per liczba kolumn: bez remountu RN rzuca "Changing numColumns
          // on the fly is not supported" (GOON-11). Zmiana kolumn też wymaga remountu.
          key={`fav-scenes-${gridColumns}`}
          data={scenesQuery.data?.items ?? []}
          keyExtractor={(s) => s.id}
          // patrz ScenesScreen: removeClippedSubviews blankuje miniaturki po scrollu.
          removeClippedSubviews={false}
          renderItem={({ item }) => (
            <SceneTile
              scene={item}
              secondLine="studio"
              onLongPress={() =>
                confirmRemove(`Remove "${item.title}" from favorites?`, () => removeScene.mutate(item.id))
              }
            />
          )}
          refreshing={isRefetching}
          onRefresh={refetch}
          ListHeaderComponent={<SceneFavoritesHeader items={scenesQuery.data?.items ?? []} />}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>
                No scene favorites yet. Tap the heart on a scene to save it here.
              </Text>
            ) : null
          }
          ListFooterComponent={scenesQuery.data?.items.length ? <Text style={styles.hint}>long-press to remove</Text> : null}
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      ) : tab === 'comics' ? (
        <FlatList
          key="fav-comics"
          data={comicsQuery.data ?? []}
          numColumns={3}
          columnWrapperStyle={{ gap: 8 }}
          keyExtractor={(c) => c.id}
          removeClippedSubviews={false}
          renderItem={({ item }) => (
            <ComicCoverCard
              comic={item}
              onPress={() => nav.navigate('ComicDetail', { id: item.id })}
              onLongPress={() =>
                confirmRemove(`Remove "${item.title}" from favorites?`, () => removeComic.mutate(item.id))
              }
            />
          )}
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>No comic favorites yet. Tap the star on a comic to save it here.</Text>
            ) : null
          }
          ListFooterComponent={comicsQuery.data?.length ? <Text style={styles.hint}>long-press to remove</Text> : null}
          contentContainerStyle={{ paddingBottom: 24, paddingTop: 8 }}
        />
      ) : tab === 'movies' ? (
        <FlatList
          key="fav-list"
          data={moviesQuery.data?.items ?? []}
          keyExtractor={(f) => f.movie_id}
          ListHeaderComponent={
            <MovieFavoritesHeader
              items={moviesQuery.data?.items ?? []}
              onOpen={(m) => {
                client.markFavoriteMovieSeen(m.movie_id).catch(() => {});
                nav.navigate('MovieDetail', { id: m.movie_id });
              }}
            />
          }
          renderItem={({ item }) => (
            <MovieRow
              fav={item}
              onPress={() => {
                client.markFavoriteMovieSeen(item.movie_id).catch(() => {});
                nav.navigate('MovieDetail', { id: item.movie_id });
              }}
              onLongPress={() =>
                confirmRemove(`Remove "${item.title}" from favorites?`, () => removeMovie.mutate(item.movie_id))
              }
            />
          )}
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>
                No movie favorites yet. Tap the star on a movie to follow.
              </Text>
            ) : null
          }
          ListFooterComponent={moviesQuery.data?.items.length ? <Text style={styles.hint}>long-press to remove</Text> : null}
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      ) : tab === 'performers' ? (
        <FlatList
          key="fav-list"
          data={performersQuery.data?.items ?? []}
          keyExtractor={(f) => f.performer_id}
          ListHeaderComponent={
            <WatchedSuggestions
              items={watchedQuery.data?.items ?? []}
              following={followPerformer.isPending ? followPerformer.variables : undefined}
              dismissed={dismissedSuggest}
              onFollow={(id) => followPerformer.mutate(id)}
              onDismiss={dismissSuggestion}
              onOpen={(w) => nav.navigate('PerformerScenes', { id: w.performer_id, name: w.canonical_name })}
            />
          }
          renderItem={({ item }) => (
            <PerformerRow
              fav={item}
              watched={watchedById.get(item.performer_id)}
              onPress={() => {
                // Capture last_seen_at PRZED markSeen, żeby PerformerScenes mógł
                // porównać scene.created_at > seenSince i pokazać NEW badge.
                const seenSince = item.last_seen_at;
                markPerformerSeen(item.performer_id);
                nav.navigate('PerformerScenes', {
                  id: item.performer_id,
                  name: item.canonical_name,
                  seenSince,
                });
              }}
              onLongPress={() =>
                confirmRemove(`Stop following ${item.canonical_name}?`, () => removePerformer.mutate(item.performer_id))
              }
            />
          )}
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>
                No performer favorites yet. Tap the star on a performer to follow.
              </Text>
            ) : null
          }
          ListFooterComponent={performersQuery.data?.items.length ? <Text style={styles.hint}>tap to open (clears the new badge) · long-press to remove</Text> : null}
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      ) : (
        <FlatList
          key="fav-list"
          data={studiosQuery.data?.items ?? []}
          keyExtractor={(f) => f.studio_id}
          renderItem={({ item }) => (
            <StudioRow
              fav={item}
              onPress={() => {
                const seenSince = item.last_seen_at;
                markStudioSeen(item.studio_id);
                nav.navigate('StudioScenes', {
                  id: item.slug,
                  studioId: item.studio_id,
                  name: item.name,
                  seenSince,
                });
              }}
              onLongPress={() =>
                confirmRemove(`Stop following ${item.name}?`, () => removeStudio.mutate(item.studio_id))
              }
            />
          )}
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>
                No studio favorites yet. Tap the star on a studio to follow.
              </Text>
            ) : null
          }
          ListFooterComponent={studiosQuery.data?.items.length ? <Text style={styles.hint}>tap to open (clears the new badge) · long-press to remove</Text> : null}
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      )}
    </View>
  );
}

/** Potwierdzenie usuniecia z ulubionych po przytrzymaniu (wszystkie cztery zakladki). */
function confirmRemove(message: string, onRemove: () => void) {
  Alert.alert('Remove favorite', message, [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Remove', style: 'destructive', onPress: onRemove },
  ]);
}

/**
 * Gora zakladki Scenes (2026-11-02, wzor z MyPGallery): karta z licznikiem i "Surprise me"
 * oraz rzad scen jeszcze nieogladanych. "Nieogladana" = brak last_played_at dla tego
 * urzadzenia (scene_play_progress), czyli nigdy nie puszczona, nie tylko nieskonczona.
 * Surprise me losuje najpierw z nieogladanych i od razu odtwarza (autoplay jak ▶ na kafelku).
 */
function SceneFavoritesHeader({ items }: { items: SceneOut[] }) {
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  const unwatched = React.useMemo(() => items.filter((s) => !s.last_played_at), [items]);
  const sites = React.useMemo(
    () => new Set(items.map((s) => s.playback_sources.find((p) => p.origin)?.origin).filter(Boolean)).size,
    [items],
  );
  if (items.length === 0) return null;
  const coverUrl = items.flatMap((s) => s.playback_sources).find((p) => p.thumbnail_url)?.thumbnail_url;

  const surprise = () => {
    const pool = unwatched.length > 0 ? unwatched : items;
    const pick = pool[Math.floor(Math.random() * pool.length)];
    Haptics.selectionAsync().catch(() => {});
    nav.navigate('SceneDetail', { id: pick.id, autoplay: true });
  };

  return (
    <View style={styles.favHeader}>
      <FavSummaryCard
        count={items.length}
        noun={items.length === 1 ? 'favorite scene' : 'favorite scenes'}
        unwatched={unwatched.length}
        extraIcon="web"
        extraText={`${sites} ${sites === 1 ? 'site' : 'sites'}`}
        coverUrl={coverUrl}
        onSurprise={surprise}
        surpriseHint="Plays a random favorite, one you have not watched yet when there is one"
      />

      {/* Rzad tylko gdy cos dzieli ulubione: wszystkie nieogladane = ta sama lista dwa razy. */}
      {unwatched.length > 0 && unwatched.length < items.length ? (
        <>
          <Text style={styles.railHead}>Not watched yet · {unwatched.length}</Text>
          <FlatList
            horizontal
            data={unwatched.slice(0, 20)}
            keyExtractor={(s) => s.id}
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.railContent}
            renderItem={({ item }) => (
              <View style={styles.railItem}>
                <SceneTile scene={item} secondLine="none" />
              </View>
            )}
          />
        </>
      ) : null}
      <Text style={styles.railHead}>All favorites</Text>
    </View>
  );
}

type IconName = React.ComponentProps<typeof MaterialCommunityIcons>['name'];

/** Karta z licznikiem na gorze zakladek Scenes i Movies: rozmyta okladka w tle, liczba,
 *  ile nieogladanych, jedna dodatkowa liczba (serwisy albo studia) i Surprise me. */
function FavSummaryCard({
  count,
  noun,
  unwatched,
  extraIcon,
  extraText,
  coverUrl,
  onSurprise,
  surpriseHint,
}: {
  count: number;
  noun: string;
  unwatched: number;
  extraIcon: IconName;
  extraText: string | null;
  coverUrl?: string | null;
  onSurprise: () => void;
  surpriseHint: string;
}) {
  return (
    <View style={styles.summary}>
      {coverUrl ? (
        <Image source={{ uri: coverUrl }} style={StyleSheet.absoluteFill} contentFit="cover" blurRadius={25} />
      ) : null}
      <View style={[StyleSheet.absoluteFill, styles.summaryTint]} />
      <View style={styles.summaryTop}>
        <Text style={styles.summaryCount}>{count}</Text>
        <Text style={styles.summaryLabel}>{noun}</Text>
      </View>
      <View style={styles.summaryChips}>
        <View style={styles.summaryChip}>
          <MaterialCommunityIcons name={unwatched ? 'eye-off-outline' : 'check'} size={14} color={theme.fg} />
          <Text style={styles.summaryChipText}>{unwatched ? `${unwatched} not watched` : 'all watched'}</Text>
        </View>
        {extraText ? (
          <View style={styles.summaryChip}>
            <MaterialCommunityIcons name={extraIcon} size={14} color={theme.fg} />
            <Text style={styles.summaryChipText}>{extraText}</Text>
          </View>
        ) : null}
      </View>
      <Pressable
        onPress={onSurprise}
        style={({ pressed }) => [styles.surpriseBtn, pressed && { opacity: 0.8 }]}
        accessibilityRole="button"
        accessibilityHint={surpriseHint}
      >
        <MaterialCommunityIcons name="dice-5-outline" size={18} color={theme.fg} />
        <Text style={styles.surpriseText}>Surprise me</Text>
      </Pressable>
    </View>
  );
}

/**
 * Gora zakladki Movies, to samo co przy scenach (2026-11-02). Nieogladany = brak
 * last_played_at z movie_play_progress tego urzadzenia. Surprise me OTWIERA film zamiast
 * odtwarzac: filmy bywaja wieloczesciowe i maja kilka linkow do wyboru.
 */
function MovieFavoritesHeader({
  items,
  onOpen,
}: {
  items: FavoriteMovieOut[];
  onOpen: (m: FavoriteMovieOut) => void;
}) {
  // Ostatnio dodane najpierw (lista pod spodem idzie alfabetycznie).
  const unwatched = React.useMemo(
    () => items.filter((m) => !m.last_played_at).sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [items],
  );
  const studios = React.useMemo(() => new Set(items.map((m) => m.studio_name).filter(Boolean)).size, [items]);
  if (items.length === 0) return null;
  const coverUrl = items.find((m) => m.poster_url)?.poster_url;

  const surprise = () => {
    const pool = unwatched.length > 0 ? unwatched : items;
    Haptics.selectionAsync().catch(() => {});
    onOpen(pool[Math.floor(Math.random() * pool.length)]);
  };

  return (
    <View style={styles.favHeader}>
      <FavSummaryCard
        count={items.length}
        noun={items.length === 1 ? 'favorite movie' : 'favorite movies'}
        unwatched={unwatched.length}
        extraIcon="domain"
        extraText={studios ? `${studios} ${studios === 1 ? 'studio' : 'studios'}` : null}
        coverUrl={coverUrl}
        onSurprise={surprise}
        surpriseHint="Opens a random favorite movie, one you have not watched yet when there is one"
      />
      {unwatched.length > 0 && unwatched.length < items.length ? (
        <>
          <Text style={styles.railHead}>Not watched yet · {unwatched.length}</Text>
          <FlatList
            horizontal
            data={unwatched.slice(0, 20)}
            keyExtractor={(m) => m.movie_id}
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.railContent}
            renderItem={({ item }) => (
              <Pressable style={styles.posterItem} onPress={() => onOpen(item)}>
                {item.poster_url ? (
                  <Image source={{ uri: item.poster_url }} style={styles.posterBig} contentFit="cover" />
                ) : (
                  <View style={[styles.posterBig, styles.posterPlaceholder]}>
                    <Text style={styles.avatarText}>{initials(item.title)}</Text>
                  </View>
                )}
                <Text style={styles.posterTitle} numberOfLines={2}>
                  {item.title}
                </Text>
              </Pressable>
            )}
          />
        </>
      ) : null}
      <Text style={styles.railHead}>All favorites</Text>
    </View>
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  const first = parts[0]?.[0] ?? '';
  const last = parts.length > 1 ? parts[parts.length - 1][0] ?? '' : '';
  return (first + last).toUpperCase() || '?';
}

// „+N" osobno dla scen i filmow (zgloszenie 5a724cc8). Starszy backend nie podaje
// rozbicia, wtedy jeden znaczek jak dawniej. Kolejnosc listy (nowosci na gorze) robi backend.
function NewBadges({ fav }: { fav: FavoriteOut | FavoriteStudioOut }) {
  if (fav.new_count <= 0) return <Text style={styles.chevron}>›</Text>;
  if (fav.new_scene_count == null || fav.new_movie_count == null) {
    return (
      <View style={styles.newBadge}>
        <Text style={styles.newBadgeText}>+{fav.new_count}</Text>
      </View>
    );
  }
  return (
    <View style={styles.newBadges}>
      {fav.new_scene_count > 0 ? (
        <View style={styles.newBadge} accessibilityLabel={`${fav.new_scene_count} new scenes`}>
          <MaterialCommunityIcons name="play-circle-outline" size={13} color={theme.fg} />
          <Text style={styles.newBadgeText}>+{fav.new_scene_count}</Text>
        </View>
      ) : null}
      {fav.new_movie_count > 0 ? (
        <View style={styles.newBadge} accessibilityLabel={`${fav.new_movie_count} new movies`}>
          <MaterialCommunityIcons name="movie-open-outline" size={13} color={theme.fg} />
          <Text style={styles.newBadgeText}>+{fav.new_movie_count}</Text>
        </View>
      ) : null}
    </View>
  );
}

/** Ile obejrzanych scen, zeby podpowiedziec ulubiona. Ponizej progu za malo, zeby cos znaczylo. */
const SUGGEST_MIN_WATCHED = 3;

/**
 * Gora zakladki Performers: aktorki, z ktorymi ogladasz duzo scen, a nie ma ich w ulubionych
 * (2026-11-02, wzor z MyPGallery "Actor watch stats"). Do 5, od najczesciej ogladanej.
 */
function WatchedSuggestions({
  items,
  following,
  dismissed,
  onFollow,
  onDismiss,
  onOpen,
}: {
  items: WatchedPerformerOut[];
  following?: string;
  /** Odrzucone krzyzykiem (zgloszenie 4bb7c5bb: chcesz ogladac, ale nie obserwowac). */
  dismissed: ReadonlySet<string>;
  onFollow: (id: string) => void;
  onDismiss: (id: string) => void;
  onOpen: (w: WatchedPerformerOut) => void;
}) {
  const picks = items
    .filter((w) => !w.is_favorite && !dismissed.has(w.performer_id) && w.watched_count >= SUGGEST_MIN_WATCHED)
    .slice(0, 5);
  if (picks.length === 0) return null;
  return (
    <View style={styles.suggestBox}>
      <Text style={styles.suggestHead}>Watched a lot</Text>
      <Text style={styles.suggestHint}>You often watch these performers. Follow them to see their new scenes here.</Text>
      {picks.map((w) => (
        <Pressable
          key={w.performer_id}
          style={({ pressed }) => [styles.suggestRow, pressed && { opacity: 0.7 }]}
          onPress={() => onOpen(w)}
        >
          <View style={styles.avatar}>
            <Text style={styles.avatarText}>{initials(w.canonical_name)}</Text>
          </View>
          <View style={styles.rowContent}>
            <Text style={styles.rowTitle} numberOfLines={1}>
              {w.canonical_name}
            </Text>
            <Text style={styles.rowMuted}>
              watched {w.watched_count} {w.watched_count === 1 ? 'scene' : 'scenes'}
            </Text>
          </View>
          <Pressable
            onPress={() => onFollow(w.performer_id)}
            disabled={following === w.performer_id}
            hitSlop={8}
            style={({ pressed }) => [styles.followBtn, (pressed || following === w.performer_id) && { opacity: 0.6 }]}
            accessibilityRole="button"
            accessibilityLabel={`Follow ${w.canonical_name}`}
          >
            <MaterialCommunityIcons name="star-plus-outline" size={16} color={theme.fg} />
            <Text style={styles.followText}>Follow</Text>
          </Pressable>
          <Pressable
            onPress={() => onDismiss(w.performer_id)}
            hitSlop={10}
            style={({ pressed }) => [styles.dismissBtn, pressed && { opacity: 0.6 }]}
            accessibilityRole="button"
            accessibilityLabel={`Don't suggest ${w.canonical_name}`}
          >
            <MaterialCommunityIcons name="close" size={18} color={theme.muted} />
          </Pressable>
        </Pressable>
      ))}
    </View>
  );
}

function PerformerRow({
  fav,
  watched,
  onPress,
  onLongPress,
}: {
  fav: FavoriteOut;
  /** Obejrzane sceny z ta aktorka na tym urzadzeniu (brak = mniej niz 2). */
  watched?: number;
  onPress: () => void;
  onLongPress: () => void;
}) {
  return (
    <Pressable
      style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
      onPress={onPress}
      onLongPress={onLongPress}
      delayLongPress={400}
    >
      <View style={styles.avatar}>
        <Text style={styles.avatarText}>{initials(fav.canonical_name)}</Text>
      </View>
      <View style={styles.rowContent}>
        <Text style={styles.rowTitle} numberOfLines={1}>
          {fav.canonical_name}
        </Text>
        <Text style={styles.rowMuted}>
          {formatCount(fav.scene_count)} {fav.scene_count === 1 ? 'scene' : 'scenes'}
          {watched ? ` · you watched ${watched}` : ''}
        </Text>
      </View>
      <NewBadges fav={fav} />
    </Pressable>
  );
}

function MovieRow({
  fav,
  onPress,
  onLongPress,
}: {
  fav: FavoriteMovieOut;
  onPress: () => void;
  onLongPress: () => void;
}) {
  return (
    <Pressable
      style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
      onPress={onPress}
      onLongPress={onLongPress}
      delayLongPress={400}
    >
      {fav.poster_url ? (
        <Image source={{ uri: fav.poster_url }} style={styles.poster} contentFit="cover" />
      ) : (
        <View style={[styles.poster, styles.posterPlaceholder]}>
          <Text style={styles.avatarText}>{initials(fav.title)}</Text>
        </View>
      )}
      <View style={styles.rowContent}>
        <Text style={styles.rowTitle} numberOfLines={1}>
          {fav.title}
        </Text>
        <Text style={styles.rowMuted}>
          {fav.release_year ?? '—'}
          {fav.studio_name ? ` · ${fav.studio_name}` : ''}
        </Text>
      </View>
      <Text style={styles.chevron}>›</Text>
    </Pressable>
  );
}

// Studio bywa WYŁĄCZNIE filmowe (Jonathan Jordan XXX 0 scen / 654 filmy, Kink Clips
// 0/616), a wiersz pokazywał wtedy „0 scenes", czyli wyglądał na pusty, mimo że badge
// „+N" liczył filmy od 2026-07-28. Pokazujemy oba, a gdy jednego nie ma, pomijamy go,
// żeby nie robić z tego „0 scenes · 654 movies".
function studioCounts(fav: FavoriteStudioOut): string {
  const parts: string[] = [];
  const movies = fav.movie_count ?? 0;
  if (fav.scene_count > 0 || movies === 0) {
    parts.push(`${formatCount(fav.scene_count)} ${fav.scene_count === 1 ? 'scene' : 'scenes'}`);
  }
  if (movies > 0) {
    parts.push(`${formatCount(movies)} ${movies === 1 ? 'movie' : 'movies'}`);
  }
  return parts.join(' · ');
}

function StudioRow({
  fav,
  onPress,
  onLongPress,
}: {
  fav: FavoriteStudioOut;
  onPress: () => void;
  onLongPress: () => void;
}) {
  return (
    <Pressable
      style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
      onPress={onPress}
      onLongPress={onLongPress}
      delayLongPress={400}
    >
      <View style={styles.avatar}>
        <Text style={styles.avatarText}>{initials(fav.name)}</Text>
      </View>
      <View style={styles.rowContent}>
        <Text style={styles.rowTitle} numberOfLines={1}>
          {fav.name}
        </Text>
        <Text style={styles.rowMuted}>
          {studioCounts(fav)}
          {fav.network ? ` · ${fav.network}` : ''}
        </Text>
      </View>
      <NewBadges fav={fav} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 16, paddingTop: 12 },
  hint: { color: theme.mutedDim, fontSize: 11, textAlign: 'center', marginTop: 4, marginBottom: 8 },

  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 12,
    marginBottom: 10,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.2,
    shadowRadius: 4,
    elevation: 3,
  },
  rowPressed: { backgroundColor: theme.bgElevated, borderColor: theme.borderFocus },

  avatar: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: theme.bgElevated,
    borderColor: theme.border,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: {
    color: theme.accentGlow,
    fontWeight: '800',
    fontSize: 13,
    letterSpacing: 0.5,
  },
  poster: {
    width: 40,
    height: 56,
    borderRadius: 6,
    backgroundColor: theme.bgElevated,
    borderColor: theme.border,
    borderWidth: 1,
  },
  posterPlaceholder: { alignItems: 'center', justifyContent: 'center' },
  rowContent: { flex: 1 },
  rowTitle: { color: theme.fg, fontWeight: '700', fontSize: 16, marginBottom: 4 },
  rowMuted: { color: theme.muted, fontSize: 13 },

  newBadges: { alignItems: 'flex-end', gap: 4 },
  newBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    backgroundColor: theme.accent,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 10,
    shadowColor: theme.accent,
    shadowOffset: { width: 0, height: 0 },
    shadowOpacity: 0.5,
    shadowRadius: 6,
    elevation: 3,
  },
  newBadgeText: { color: theme.fg, fontWeight: '800', fontSize: 13 },
  chevron: { color: theme.mutedDim, fontSize: 22, fontWeight: '300' },

  emptyText: {
    color: theme.muted,
    textAlign: 'center',
    marginTop: 48,
    fontSize: 15,
    paddingHorizontal: 24,
    lineHeight: 22,
  },
  error: { color: theme.bad, padding: 16 },

  favHeader: { marginBottom: 4 },
  summary: {
    borderRadius: 16,
    overflow: 'hidden',
    padding: 16,
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: theme.border,
  },
  summaryTint: { backgroundColor: 'rgba(21,17,13,0.55)' },
  summaryTop: { flexDirection: 'row', alignItems: 'baseline', gap: 8 },
  summaryCount: { color: theme.fg, fontSize: 34, fontFamily: fonts.display },
  summaryLabel: { color: theme.fg, fontSize: 15, fontFamily: fonts.medium },
  summaryChips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 10 },
  summaryChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    backgroundColor: 'rgba(0,0,0,0.45)',
  },
  summaryChipText: { color: theme.fg, fontSize: 12, fontFamily: fonts.medium },
  surpriseBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    gap: 8,
    marginTop: 14,
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 999,
    backgroundColor: theme.accent,
  },
  surpriseText: { color: theme.fg, fontSize: 14, fontFamily: fonts.display },
  railHead: {
    color: theme.muted,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 1.2,
    fontWeight: '700',
    marginTop: 18,
    marginBottom: 10,
  },
  railContent: { gap: 10 },
  railItem: { width: 170 },
  posterItem: { width: 110 },
  posterBig: {
    width: 110,
    aspectRatio: 2 / 3,
    borderRadius: 8,
    backgroundColor: theme.bgElevated,
    borderColor: theme.border,
    borderWidth: 1,
  },
  posterTitle: { color: theme.fg, fontSize: 12, lineHeight: 16, marginTop: 6 },

  suggestBox: {
    padding: 14,
    marginBottom: 14,
    borderRadius: 16,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
  },
  suggestHead: {
    color: theme.muted,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 1.2,
    fontWeight: '700',
  },
  suggestHint: { color: theme.muted, fontSize: 13, lineHeight: 18, marginTop: 4, marginBottom: 6 },
  suggestRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 8 },
  followBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 999,
    backgroundColor: theme.accent,
  },
  followText: { color: theme.fg, fontSize: 13, fontFamily: fonts.display },
  dismissBtn: { marginLeft: 6, padding: 4 },
});
