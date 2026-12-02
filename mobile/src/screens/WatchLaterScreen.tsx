// Lista "Watch later" (zgloszenie cbbd8835, 24.11.2026): sceny i filmy odlozone na pozniej.
// Dodaje sie zegarem na ekranie sceny albo filmu i z menu przytrzymania kafelka. Obejrzane
// do konca schodza z listy same (backend przy zapisie postepu), przytrzymanie tutaj zdejmuje.
import { useIsFocused, useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQuery } from '@tanstack/react-query';
import React from 'react';
import { ActivityIndicator, Alert, FlatList, StyleSheet, Text, View } from 'react-native';

import { useClient } from '../ClientContext';
import { MoviePosterCard } from '../components/MoviePosterCard';
import { SceneTile, sceneGridProps } from '../components/SceneTile';
import { type WatchLaterKind, WATCH_LATER_KEY, useSetWatchLater } from '../lib/watchLater';
import type { RootStackParamList } from '../navigation';
import { usePreferences } from '../PreferencesContext';
import { theme } from '../theme';
import { SegmentTabs, Toolbar } from '../ui';

type Tab = 'scenes' | 'movies';

const MOVIE_COLS = 3;

/** Krotka lista w siatce: ostatni rzad dopelniony pustymi miejscami, inaczej dwa plakaty
 *  albo jedna scena rozciagaja sie na cala szerokosc (karty maja flex: 1). */
function padRow<T>(items: T[], cols: number): (T | null)[] {
  const rest = cols > 1 ? (cols - (items.length % cols)) % cols : 0;
  return rest ? [...items, ...Array<null>(rest).fill(null)] : items;
}

export function WatchLaterScreen() {
  const client = useClient();
  const { gridColumns } = usePreferences();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'WatchLater'>>();
  const setWatchLater = useSetWatchLater();
  const [tab, setTab] = React.useState<Tab>('scenes');

  const query = useQuery({ queryKey: WATCH_LATER_KEY, queryFn: () => client.listWatchLater() });
  const { data, isLoading, isRefetching, error, refetch } = query;
  const scenes = data?.scenes ?? [];
  const movies = data?.movies ?? [];

  // Po obejrzeniu czegos z listy wraca sie tu przyciskiem wstecz: obejrzane do konca ma juz
  // zniknac, wiec przy kazdym powrocie jedno lekkie odswiezenie.
  const focused = useIsFocused();
  React.useEffect(() => {
    if (focused) refetch({ cancelRefetch: false });
  }, [focused, refetch]);

  // Sam film na liscie: od razu zakladka Movies zamiast pustych scen (raz, przy pierwszych danych).
  const autoTabDone = React.useRef(false);
  React.useEffect(() => {
    if (!data || autoTabDone.current) return;
    autoTabDone.current = true;
    if (data.scenes.length === 0 && data.movies.length > 0) setTab('movies');
  }, [data]);

  const confirmRemove = (kind: WatchLaterKind, id: string, title: string) => {
    Alert.alert('Remove from Watch later?', title, [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: () => void setWatchLater(kind, id, false) },
    ]);
  };

  const hint = (
    <Text style={styles.hint}>finished ones drop off by themselves · long-press to remove</Text>
  );

  return (
    <View style={styles.container}>
      <Toolbar>
        <SegmentTabs
          tabs={[
            { key: 'scenes', label: 'Scenes', count: scenes.length },
            { key: 'movies', label: 'Movies', count: movies.length },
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
          // Zmiana liczby kolumn wymaga remountu (GOON-11), jak w ulubionych.
          key={`later-scenes-${gridColumns}`}
          data={padRow(scenes, gridColumns)}
          keyExtractor={(s, i) => s?.id ?? `pad-${i}`}
          renderItem={({ item }) =>
            item ? (
              <SceneTile
                scene={item}
                secondLine="studio"
                onLongPress={() => confirmRemove('scene', item.id, item.title)}
              />
            ) : (
              <View style={styles.pad} />
            )
          }
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>
                Nothing saved for later. Tap the clock on a scene, or press and hold a tile and pick
                Watch later.
              </Text>
            ) : null
          }
          ListFooterComponent={scenes.length ? hint : null}
          contentContainerStyle={{ paddingBottom: 24 }}
        />
      ) : (
        <FlatList
          key="later-movies"
          data={padRow(movies, MOVIE_COLS)}
          numColumns={MOVIE_COLS}
          columnWrapperStyle={{ gap: 8 }}
          keyExtractor={(m, i) => m?.id ?? `pad-${i}`}
          removeClippedSubviews={false}
          renderItem={({ item }) =>
            item ? (
              <MoviePosterCard
                movie={item}
                onPress={() => nav.navigate('MovieDetail', { id: item.id })}
                onLongPress={() => confirmRemove('movie', item.id, item.title)}
              />
            ) : (
              <View style={styles.pad} />
            )
          }
          refreshing={isRefetching}
          onRefresh={refetch}
          ListEmptyComponent={
            !isLoading ? (
              <Text style={styles.emptyText}>
                No movies saved for later. Tap the clock on a movie, or press and hold a poster and
                pick Watch later.
              </Text>
            ) : null
          }
          ListFooterComponent={movies.length ? hint : null}
          contentContainerStyle={{ paddingBottom: 24, paddingTop: 8 }}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 16, paddingTop: 12 },
  hint: { color: theme.mutedDim, fontSize: 11, textAlign: 'center', marginTop: 4, marginBottom: 8 },
  emptyText: {
    color: theme.muted,
    textAlign: 'center',
    marginTop: 48,
    fontSize: 15,
    paddingHorizontal: 24,
    lineHeight: 22,
  },
  error: { color: theme.bad, padding: 16 },
  pad: { flex: 1 },
});
