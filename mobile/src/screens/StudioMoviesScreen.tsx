// Filmy wybranego studia (filter studio_slugs=<slug>). Mirror StudioScenesScreen, ale
// grid plakatów filmów (MoviePosterCard) zamiast SceneTile. Wchodzi się tu klikając
// studio w MovieDetail, więc dociera do KAŻDEGO studia, nie tylko top-40 z MovieFiltersSheet.
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React from 'react';
import { ActivityIndicator, FlatList, StyleSheet, Text, View } from 'react-native';
import { useClient } from '../ClientContext';
import { MoviePosterCard } from '../components/MoviePosterCard';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import { HeaderIconButton } from '../ui';

const PER_PAGE = 30;
// 3 kolumny, parytet z MoviesScreen (plakaty 2:3, 50% więcej filmów na ekran).
const NUM_COLS = 3;

export function StudioMoviesScreen() {
  const client = useClient();
  const queryClient = useQueryClient();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'StudioMovies'>>();
  const route = useRoute<RouteProp<RootStackParamList, 'StudioMovies'>>();
  // `slug` to studio.slug (backend MoviesListParams.studio_slugs). `studioId` (UUID)
  // tylko do favorite/star (favorites-studios są po UUID).
  const { slug, name, studioId } = route.params;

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

  React.useLayoutEffect(() => {
    navigation.setOptions({
      title: name,
      headerRight: () => (
        <HeaderIconButton
          icon={isFavorite ? 'star' : 'star-outline'}
          active={isFavorite}
          accessibilityLabel={isFavorite ? 'Remove from favorites' : 'Add to favorites'}
          onPress={() => (isFavorite ? removeMutation.mutate() : addMutation.mutate())}
          disabled={addMutation.isPending || removeMutation.isPending}
        />
      ),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [navigation, name, isFavorite, addMutation.isPending, removeMutation.isPending]);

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
    // NIE ['studio-movies', slug]: ten klucz ma zwykle useQuery w StudioScenesScreen
    // (zakladka Movies) i trzyma tam {items,...} bez `pages`. Po przejsciu StudioScenes ->
    // MovieDetail -> studio ta infinite query dostawala z cache cudzy ksztalt i react-query
    // wywalal sie na `pages.length` (Sentry 140915208, 6 osob, od 2026-08-16).
    queryKey: ['studio-movies-pages', slug],
    queryFn: ({ pageParam = 1 }) =>
      client.listMovies({
        studio_slugs: [slug],
        sort: 'release_year',
        page: pageParam,
        per_page: PER_PAGE,
      }),
    initialPageParam: 1,
    getNextPageParam: (last) => {
      if (!last) return undefined;
      const loaded = last.page * last.per_page;
      return loaded < last.total ? last.page + 1 : undefined;
    },
  });

  const items = data?.pages.flatMap((p) => p.items) ?? [];
  const total = data?.pages[0]?.total ?? 0;

  return (
    <View style={styles.container}>
      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      <FlatList
        data={items}
        numColumns={NUM_COLS}
        keyExtractor={(m) => m.id}
        removeClippedSubviews={false}
        renderItem={({ item }) => (
          <MoviePosterCard
            movie={item}
            onPress={() => navigation.navigate('MovieDetail', { id: item.id })}
          />
        )}
        refreshing={isRefetching}
        onRefresh={refetch}
        ListHeaderComponent={
          total > 0 ? (
            <Text style={styles.subtitle}>
              {total} {total === 1 ? 'film' : 'films'}
            </Text>
          ) : null
        }
        ListEmptyComponent={!isLoading ? <Text style={styles.muted}>no movies</Text> : null}
        contentContainerStyle={{ paddingBottom: 24, paddingHorizontal: 6 }}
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
  container: { flex: 1, backgroundColor: theme.bg, paddingTop: 8 },
  subtitle: { color: theme.muted, fontSize: 12, paddingHorizontal: 10, paddingTop: 6, paddingBottom: 8 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 24 },
  error: { color: theme.bad, padding: 12 },
});
