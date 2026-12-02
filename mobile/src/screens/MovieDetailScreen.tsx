// Detail filmu, plakat, opis, cast, chaptery, mirrory.
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Image } from 'expo-image';
import React from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useClient } from '../ClientContext';
import { BlurBackdrop } from '../components/BlurBackdrop';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import { HeaderIconButton } from '../ui';
import type { PlaybackSource } from '../types';
import { usePlaybackStart } from '../lib/usePlaybackStart';
import { useSetWatchLater } from '../lib/watchLater';
import { clock } from '../lib/formatDuration';

export function MovieDetailScreen() {
  const client = useClient();
  const queryClient = useQueryClient();
  const route = useRoute<RouteProp<RootStackParamList, 'MovieDetail'>>();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList, 'MovieDetail'>>();
  const { id, autoplay } = route.params;

  const { data, isLoading, error } = useQuery({
    queryKey: ['movie', id],
    queryFn: () => client.getMovie(id),
  });

  const isFav = data?.is_favorite ?? false;
  const favMutation = useMutation({
    mutationFn: async () => {
      if (isFav) await client.removeFavoriteMovie(id);
      else await client.addFavoriteMovie(id);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['movie', id] });
      queryClient.invalidateQueries({ queryKey: ['favorites-movies'] });
    },
  });

  const isLater = data?.is_watch_later ?? false;
  const setWatchLater = useSetWatchLater();
  const [laterBusy, setLaterBusy] = React.useState(false);
  const toggleLater = React.useCallback(async () => {
    setLaterBusy(true);
    await setWatchLater('movie', id, !isLater, { toast: true });
    setLaterBusy(false);
  }, [setWatchLater, id, isLater]);

  React.useLayoutEffect(() => {
    navigation.setOptions({
      title: data?.title ?? 'Movie',
      headerRight: () => (
        <View style={styles.headerIcons}>
          <HeaderIconButton
            icon={isLater ? 'clock-check' : 'clock-plus-outline'}
            active={isLater}
            accessibilityLabel={isLater ? 'Remove from Watch later' : 'Watch later'}
            onPress={toggleLater}
            disabled={laterBusy || !data}
          />
          <HeaderIconButton
            icon={isFav ? 'star' : 'star-outline'}
            active={isFav}
            accessibilityLabel={isFav ? 'Remove from favorites' : 'Add to favorites'}
            onPress={() => favMutation.mutate()}
            disabled={favMutation.isPending}
          />
        </View>
      ),
    });
  }, [navigation, data?.title, isFav, favMutation, isLater, toggleLater, laterBusy, data]);

  if (isLoading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.fg} />
      </View>
    );
  }
  if (error instanceof Error) {
    return (
      <View style={styles.center}>
        <Text style={styles.errorText}>{error.message}</Text>
      </View>
    );
  }
  if (!data) return null;

  const durSec = data.duration_sec ?? 0;
  const durHours = Math.floor(durSec / 3600);
  const dur = durSec
    ? `${durHours > 0 ? `${durHours}h ` : ''}${Math.floor((durSec % 3600) / 60)}min`
    : null;

  return (
    <ScrollView style={styles.container} contentContainerStyle={{ paddingBottom: 32 }}>
      {/* Rozmyta okladka pod okladka, opisem i obsada (2026-11-02, jak w szczegolach sceny). */}
      {data.poster_url ? <BlurBackdrop url={data.poster_url} height={560} /> : null}
      <View style={styles.heroRow}>
        {data.poster_url ? (
          <Image source={{ uri: data.poster_url }} style={styles.poster} contentFit="cover" />
        ) : (
          <View style={[styles.poster, styles.posterPlaceholder]} />
        )}
        <View style={styles.heroMeta}>
          <Text style={styles.title}>{data.title}</Text>
          <Text style={styles.subtitle}>
            {data.release_year ?? '—'}
            {data.studio ? (
              <Text>
                {' · '}
                <Text
                  style={styles.studioLink}
                  onPress={() =>
                    navigation.navigate('StudioMovies', {
                      slug: data.studio!.slug,
                      name: data.studio!.name,
                      studioId: data.studio!.id,
                    })
                  }
                >
                  {data.studio.name}
                </Text>
              </Text>
            ) : null}
            {dur ? ` · ${dur}` : ''}
          </Text>
          {data.director ? <Text style={styles.subtitle}>dir. {data.director}</Text> : null}
          {data.country ? <Text style={styles.subtitle}>{data.country}</Text> : null}
        </View>
      </View>

      {data.description ? (
        <View style={styles.section}>
          <Text style={styles.body}>{data.description}</Text>
        </View>
      ) : null}

      {data.performers.length > 0 ? (
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Cast</Text>
          <View style={styles.chipRow}>
            {data.performers.map((p) => (
              <Pressable
                key={p.id}
                style={styles.chip}
                onPress={() =>
                  navigation.navigate('PerformerScenes', { id: p.id, name: p.canonical_name })
                }
              >
                <Text style={styles.chipText}>{p.canonical_name}</Text>
              </Pressable>
            ))}
          </View>
        </View>
      ) : null}

      {data.tags.length > 0 ? (
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Genres</Text>
          <View style={styles.chipRow}>
            {data.tags.map((t) => (
              <View key={t.id} style={styles.tagChip}>
                <Text style={styles.chipText}>{t.name}</Text>
              </View>
            ))}
          </View>
        </View>
      ) : null}

      {data.chapters.length > 0 ? (
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Chapters ({data.chapters.length})</Text>
          {data.chapters.map((c) => (
            <View key={c.chapter_index} style={styles.chapterRow}>
              <Text style={styles.chapterIndex}>{c.chapter_index + 1}.</Text>
              <Text style={styles.chapterTitle}>{c.title ?? `Part ${c.chapter_index + 1}`}</Text>
              {c.start_sec != null ? (
                <Text style={styles.chapterTime}>{clock(c.start_sec)}</Text>
              ) : null}
            </View>
          ))}
        </View>
      ) : null}

      {data.playback_sources.length > 0 ? (
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>
            Watch on ({data.playback_sources.length})
          </Text>
          <View style={styles.chipRow}>
            {data.playback_sources.map((p, i) => (
              <WatchChip
                key={p.id}
                pb={p}
                movieId={data.id}
                title={data.title}
                // Play z plakatu: pierwszy link (serwer uklada od najszybszego) startuje sam.
                autoPlay={!!autoplay && i === 0}
                onAutoPlayConsumed={() => navigation.setParams({ autoplay: false })}
              />
            ))}
          </View>
          <Text style={styles.chipHint}>long-press: open in browser / mark as broken</Text>
        </View>
      ) : null}
    </ScrollView>
  );
}

function WatchChip({
  pb,
  movieId,
  title,
  autoPlay = false,
  onAutoPlayConsumed,
}: {
  pb: PlaybackSource;
  movieId: string;
  title: string;
  autoPlay?: boolean;
  onAutoPlayConsumed?: () => void;
}) {
  const playback = usePlaybackStart({
    kind: 'movie',
    entityId: movieId,
    title,
    durationSec: pb.duration_sec ?? null,
    source: pb,
  });
  // Jak SceneDetail: start raz na mount, param czyszczony od razu, zeby po powrocie z
  // odtwarzacza film nie zaczynal sie od nowa.
  const didAutoPlayRef = React.useRef(false);
  React.useEffect(() => {
    if (autoPlay && !didAutoPlayRef.current) {
      didAutoPlayRef.current = true;
      onAutoPlayConsumed?.();
      void playback.start();
    }
    // start celowo poza deps: strzal raz na mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPlay]);

  return (
    <>
      <Pressable
        style={[styles.watchChip, playback.resolving && styles.watchChipLoading]}
        onPress={playback.start}
        onLongPress={playback.onLongPress}
        delayLongPress={500}
        disabled={playback.resolving}
      >
        <Text style={styles.watchChipText}>▶ {sourceLabel(pb.origin)}</Text>
      </Pressable>
      {playback.modals}
    </>
  );
}

// Pelne filmy z tubow (od 23.11.2026) maja origin sceny, np. 'tube:porntrexcom': pokazujemy
// sama nazwe serwisu. Reszta ('pandamovies:luluvido', 'paradisehill') bez zmian.
function sourceLabel(origin: string): string {
  if (!origin.startsWith('tube:')) return origin;
  return origin.slice(5).replace(/(com|org|net|xxx|ph|to|tv|cc)$/i, '') || origin;
}

const styles = StyleSheet.create({
  headerIcons: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  container: { flex: 1, backgroundColor: theme.bg },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  errorText: { color: theme.bad },

  heroRow: { flexDirection: 'row', padding: 12, gap: 12 },
  // Obwodka oddziela okladke od jej rozmytej kopii w tle.
  poster: {
    width: 120,
    aspectRatio: 2 / 3,
    borderRadius: 8,
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.12)',
  },
  posterPlaceholder: { width: 120 },
  heroMeta: { flex: 1, gap: 4 },
  title: { color: theme.fg, fontSize: 18, fontWeight: '700' },
  subtitle: { color: theme.muted, fontSize: 13 },
  studioLink: { color: theme.accentText, fontWeight: '600' },

  section: { paddingHorizontal: 14, paddingVertical: 10 },
  sectionTitle: { color: theme.fg, fontSize: 14, fontWeight: '700', marginBottom: 8 },
  body: { color: theme.fg, fontSize: 13, lineHeight: 19 },

  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  chip: {
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  tagChip: {
    backgroundColor: 'rgba(255,255,255,0.05)',
    borderRadius: 12,
    paddingHorizontal: 9,
    paddingVertical: 4,
  },
  chipText: { color: theme.fg, fontSize: 12 },
  watchChip: {
    backgroundColor: theme.accent,
    borderRadius: 14,
    paddingHorizontal: 12,
    paddingVertical: 7,
  },
  watchChipLoading: { opacity: 0.5 },
  watchChipText: { color: theme.fg, fontSize: 12, fontWeight: '700' },
  chipHint: { color: theme.muted, fontSize: 11, marginTop: 8, fontStyle: 'italic' },

  chapterRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 6, gap: 8 },
  chapterIndex: { color: theme.muted, fontSize: 13, width: 28 },
  chapterTitle: { color: theme.fg, fontSize: 14, flex: 1 },
  chapterTime: { color: theme.muted, fontSize: 12 },
});
