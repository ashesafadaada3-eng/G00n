// Sceny dla wybranego tagu. Reuse listScenes z parameter `tags=<slug>`.
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import React from 'react';
import { FlatList, StyleSheet, Text, View } from 'react-native';
import { SceneTile, sceneGridProps } from '../components/SceneTile';
import { SceneGridSkeleton } from '../components/SceneGridSkeleton';
import { PagedFooter, usePagedScenes } from '../lib/usePagedScenes';
import { usePreferences } from '../PreferencesContext';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';

export function TagScenesScreen() {
  const { gridColumns } = usePreferences();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'TagScenes'>>();
  const route = useRoute<RouteProp<RootStackParamList, 'TagScenes'>>();
  const { slug, name, vertical } = route.params;

  React.useLayoutEffect(() => {
    navigation.setOptions({ title: name });
  }, [navigation, name]);

  const list = usePagedScenes(['tag-scenes', slug, vertical ?? null], {
    tags: [slug],
    // 0 = nie nakładaj progu długości. User wszedł JAWNIE w tę pozycję, więc
    // ukrywanie scen o nieznanej długości (w SQL NULL nie przechodzi `>= 60`)
    // wyglądało jak pusty albo zatrzymany serwis. Patrz komentarz w api.ts.
    min_duration_sec: 0,
    // Wertykał przyniesiony ze sceny. Bez niego backend wycina wszystkie sekcje
    // poboczne, więc tag kliknięty w anime pokazywał sceny spoza anime (e9de414c).
    vertical: vertical ?? undefined,
    sort: 'release_date',
    has_playback: true,
  });
  const { data, items, total, totalLabel, isLoading, error, refetch, isRefetching } = list;

  return (
    <View style={styles.container}>
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      {isLoading ? (
        <SceneGridSkeleton count={10} />
      ) : (
      <FlatList
        {...sceneGridProps(gridColumns)}
        data={items}
        keyExtractor={(s) => s.id}
        removeClippedSubviews={false}
        renderItem={({ item }) => <SceneTile scene={item} secondLine="studio" />}
        refreshing={isRefetching}
        onRefresh={refetch}
        onEndReached={list.loadMore}
        onEndReachedThreshold={0.5}
        ListHeaderComponent={
          data ? (
            <Text style={styles.subtitle}>
              {totalLabel} {total === 1 ? 'scene' : 'scenes'} · with playback
            </Text>
          ) : null
        }
        ListFooterComponent={<PagedFooter list={list} />}
        ListEmptyComponent={<Text style={styles.muted}>no scenes</Text>}
        contentContainerStyle={{ paddingBottom: 24 }}
      />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 12, paddingTop: 8 },
  subtitle: { color: theme.muted, marginBottom: 8, paddingHorizontal: 4 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 24 },
  error: { color: theme.bad, padding: 12 },
});
