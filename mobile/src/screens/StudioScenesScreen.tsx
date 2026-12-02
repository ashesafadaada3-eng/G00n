// Sceny I FILMY wybranego studia (filter studio_slugs=<slug>). Mirror PerformerScenesScreen.
//
// Zakładka Movies dodana 2026-08-13 (zgłoszenie: "polubione studio od filmów nie pokazuje
// nowych filmów i nie ma +1"). Backend liczył je poprawnie (`_merged_new_counts` scala
// sceny i filmy od 2026-07-28), ale tapnięcie ulubionego studia robiło dwie rzeczy naraz:
// `markStudioSeen` ZEROWAŁO licznik i wchodziło na ekran WYŁĄCZNIE ze scenami. Gdy "+N"
// pochodziło z nowych filmów, badge znikał, a filmy nie miały się gdzie pokazać.
// `StudioMoviesScreen` istniał, ale dało się do niego wejść tylko z detalu filmu.
// Studios używają slug filter (nie id), backend ScenesListParams ma `studio_slugs`,
// nie `studio_ids`. Dlatego nav param dla StudioScenes wymaga slug, przekazujemy go
// z FavoritesScreen (mamy w FavoriteStudioOut.slug).
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { MoviePosterCard } from '../components/MoviePosterCard';
import { SceneTile, sceneGridProps } from '../components/SceneTile';
import { SHORT_CLIP_SEC, ShortClipsBar } from '../components/ShortClipsBar';
import { ErrorBoundary } from '../ErrorBoundary';
import { sortNewFirst } from '../lib/newScenes';
import { PagedFooter, usePagedScenes } from '../lib/usePagedScenes';
import { useClient } from '../ClientContext';
import { usePreferences } from '../PreferencesContext';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import { HeaderIconButton, SegmentTabs, Toolbar } from '../ui';
import type { SceneOut } from '../types';

type Tab = 'scenes' | 'movies';

const MOVIE_COLS = 2;

export function StudioScenesScreen() {
  const client = useClient();
  const { gridColumns } = usePreferences();
  const queryClient = useQueryClient();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'StudioScenes'>>();
  const route = useRoute<RouteProp<RootStackParamList, 'StudioScenes'>>();
  // `id` w nav params dla StudioScenes to studio.slug (nie UUID), żeby pasowało do
  // backend ScenesListParams.studio_slugs. Trzymamy tę nazwę dla spójności z
  // PerformerScenes, ale w handlerach favorite/blacklist używamy studioId (UUID)
  // który dodajemy jako kolejny param.
  const { id: slug, name, seenSince, studioId, vertical } = route.params;
  const [tab, setTab] = React.useState<Tab>('scenes');

  // Sam stan gwiazdki (bez liczników +N, patrz PerformerScenesScreen). Klucz pod
  // ['favorites-studios'], więc invalidate tamtego klucza odświeża też ten.
  const favoritesQuery = useQuery({
    queryKey: ['favorites-studios', 'ids'],
    queryFn: () => client.listFavoriteStudios({ counts: false }),
    staleTime: 30_000,
  });
  const isFavorite = !!favoritesQuery.data?.items.find((f) => f.studio_id === studioId);

  const addMutation = useMutation({
    mutationFn: () => client.addFavoriteStudio(studioId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites-studios'] }),
  });
  const removeMutation = useMutation({
    mutationFn: () => client.removeFavoriteStudio(studioId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['favorites-studios'] }),
  });

  const blacklistMutation = useMutation({
    mutationFn: () => client.addBlacklist('studio', studioId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
      queryClient.invalidateQueries({ queryKey: ['studio-scenes', slug] });
      navigation.goBack();
    },
  });

  const onHide = () => {
    Alert.alert(
      'Hide studio',
      `Hide all scenes from ${name}? You can undo this from Settings → Blacklist.`,
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Hide', style: 'destructive', onPress: () => blacklistMutation.mutate() },
      ],
    );
  };

  // Mark seen przy wejściu (jeśli już ulubiony), zerujemy badge nowych scen
  React.useEffect(() => {
    if (isFavorite) {
      client.markFavoriteStudioSeen(studioId).then(() => {
        queryClient.invalidateQueries({ queryKey: ['favorites-studios'] });
      }).catch(() => {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isFavorite, studioId]);

  React.useLayoutEffect(() => {
    navigation.setOptions({
      title: name,
      headerRight: () => (
        <View style={{ flexDirection: 'row', gap: 4, alignItems: 'center' }}>
          <HeaderIconButton icon="eye-off-outline" muted accessibilityLabel="Hide" onPress={onHide} />
          <HeaderIconButton
            icon={isFavorite ? 'star' : 'star-outline'}
            active={isFavorite}
            accessibilityLabel={isFavorite ? 'Remove from favorites' : 'Add to favorites'}
            onPress={() => (isFavorite ? removeMutation.mutate() : addMutation.mutate())}
            disabled={addMutation.isPending || removeMutation.isPending}
          />
        </View>
      ),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [navigation, name, isFavorite, addMutation.isPending, removeMutation.isPending]);

  // Krotkie klipy ukryte, dopoki user ich nie odslonil (jak na stronie osoby).
  const [showShort, setShowShort] = React.useState(false);
  const list = usePagedScenes(['studio-scenes', slug, vertical ?? null, showShort], {
    studio_slugs: [slug],
    vertical: vertical ?? undefined,
    hide_short_sec: showShort ? undefined : SHORT_CLIP_SEC,
    // 0 = nie nakładaj progu długości. User wszedł JAWNIE w tę pozycję, więc
    // ukrywanie scen o nieznanej długości (w SQL NULL nie przechodzi `>= 60`)
    // wyglądało jak pusty albo zatrzymany serwis. Patrz komentarz w api.ts.
    min_duration_sec: 0,
    sort: 'release_date',
    has_playback: true,
  });
  const { data, items, totalLabel, isLoading, error, refetch, isRefetching } = list;

  // Lazy jak u performera: fetch dopiero po przełączeniu, żeby wejście na studio
  // nie ciągnęło dwóch list naraz.
  const moviesQuery = useQuery({
    queryKey: ['studio-movies', slug],
    queryFn: () =>
      client.listMovies({
        studio_slugs: [slug],
        sort: 'release_date',
        per_page: 100,
        has_playback: true,
      }),
    enabled: tab === 'movies',
  });

  const movies = moviesQuery.data?.items ?? [];
  const moviesTotal = moviesQuery.data?.total ?? 0;

  const sortedItems = React.useMemo<SceneOut[]>(
    () => sortNewFirst(items, seenSince),
    [items, seenSince],
  );

  return (
    <View style={styles.container}>
      {/* Pasek zakładek ZAWSZE widoczny, też podczas ładowania: gdyby siedział w
          ListHeaderComponent, pierwsze wejście na Movies dałoby pusty ekran bez
          drogi powrotnej (ta sama pułapka co w PerformerScenesScreen). Liczniki są
          w zakładkach, osobny wiersz "N scenes" pod nimi zniknął (2026-09-15). */}
      <Toolbar>
        <SegmentTabs
          tabs={[
            { key: 'scenes', label: 'Scenes', count: data ? totalLabel : undefined },
            { key: 'movies', label: 'Movies', count: moviesTotal },
          ]}
          value={tab}
          onChange={setTab}
        />
      </Toolbar>

      {tab === 'scenes' ? (
        <>
          {isLoading && <ActivityIndicator color={theme.fg} />}
          {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

          <FlatList
            {...sceneGridProps(gridColumns)}
            key={`studio-scenes-${gridColumns}`}
            data={sortedItems}
            keyExtractor={(s) => s.id}
            removeClippedSubviews={false}
            renderItem={({ item }) => (
              <SceneTile scene={item} seenSince={seenSince} secondLine="performers" />
            )}
            refreshing={isRefetching}
            onRefresh={refetch}
            onEndReached={list.loadMore}
            onEndReachedThreshold={0.5}
            ListHeaderComponent={
              showShort ? null : <ShortClipsBar hidden={list.hiddenShort} onShow={() => setShowShort(true)} />
            }
            ListFooterComponent={<PagedFooter list={list} />}
            ListEmptyComponent={!isLoading ? <Text style={styles.muted}>no scenes</Text> : null}
            contentContainerStyle={{ paddingBottom: 24 }}
          />
        </>
      ) : (
        // Boundary jak przy performerach: krach w drzewie Movies (malformed poster_url,
        // VirtualizedList z numColumns=2) nie ma wywalać całego ekranu.
        <ErrorBoundary scope="studioscenes-movies">
          {moviesQuery.isLoading && <ActivityIndicator color={theme.fg} />}
          {moviesQuery.error instanceof Error && (
            <Text style={styles.error}>{moviesQuery.error.message}</Text>
          )}
          <FlatList
            // Explicit key wymusza czysty remount przy zmianie zakładki: scenes ma inne
            // numColumns niż movies, a reuse VirtualizedList potrafi wywalić natywny
            // lifecycle na Androidzie.
            key="studio-movies-list"
            data={movies}
            numColumns={MOVIE_COLS}
            removeClippedSubviews={false}
            keyExtractor={(m) => m.id}
            renderItem={({ item }) => (
              <MoviePosterCard
                movie={item}
                onPress={() => navigation.navigate('MovieDetail', { id: item.id })}
              />
            )}
            refreshing={moviesQuery.isRefetching}
            onRefresh={moviesQuery.refetch}
            ListEmptyComponent={
              !moviesQuery.isLoading ? (
                <Text style={styles.muted}>no movies for this studio</Text>
              ) : null
            }
            columnWrapperStyle={{ gap: 10 }}
            contentContainerStyle={{ paddingBottom: 24 }}
          />
        </ErrorBoundary>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 12, paddingTop: 8 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 24 },
  error: { color: theme.bad, padding: 12 },
});
