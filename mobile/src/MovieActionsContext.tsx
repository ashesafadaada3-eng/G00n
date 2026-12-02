/**
 * MovieActions: scalanie duplikatow filmow przytrzymaniem, jak przy scenach
 * (SceneActionsContext). Zgloszenie f8c9486e (2026-10-16): te same filmy z dwoch zrodel,
 * ktorych automat nie zlaczyl, np. "Hardcore Gangbangs 8" i "Hardcore Gangbangs VIII".
 *
 * Przytrzymany film ZOSTAJE, kolejne tapniecia zaznaczaja jego duplikaty, przycisk
 * w bannerze scala wszystkie naraz (`POST /movies/{keep}/merge/{drop}` w petli).
 * Kontekst, bo MoviePosterCard jest wspolny dla kilku ekranow.
 */
import { useQueryClient } from '@tanstack/react-query';
import React from 'react';
import { ActivityIndicator, Alert, Pressable, StyleSheet, Text, View } from 'react-native';

import { useClient } from './ClientContext';
import { useSetWatchLater } from './lib/watchLater';
import { theme } from './theme';
import type { MovieOut } from './types';

interface MovieActionsCtx {
  keeper: MovieOut | null;
  isSelecting: boolean;
  isMarked: (movieId: string) => boolean;
  openActions: (movie: MovieOut) => void;
  toggleDuplicate: (movie: MovieOut) => void;
}

const Ctx = React.createContext<MovieActionsCtx | null>(null);

/** Bez providera (np. w testach) karta dziala jak zwykly przycisk. */
export function useMovieActions(): MovieActionsCtx | null {
  return React.useContext(Ctx);
}

const MOVIE_LIST_KEYS = ['movies', 'performer-movies', 'studio-movies', 'studio-movies-pages', 'favorites-movies'];

export function MovieActionsProvider({ children }: { children: React.ReactNode }) {
  const client = useClient();
  const queryClient = useQueryClient();
  const [keeper, setKeeper] = React.useState<MovieOut | null>(null);
  const [marked, setMarked] = React.useState<MovieOut[]>([]);
  const [merging, setMerging] = React.useState(false);

  const reset = React.useCallback(() => {
    setKeeper(null);
    setMarked([]);
  }, []);

  const setWatchLater = useSetWatchLater();
  const openActions = React.useCallback(
    (movie: MovieOut) => {
      if (keeper) return;
      Alert.alert(movie.title, 'Movie actions', [
        { text: 'Merge duplicates into this', onPress: () => setKeeper(movie) },
        { text: 'Cancel', style: 'cancel' },
        { text: 'Watch later', onPress: () => void setWatchLater('movie', movie.id, true, { toast: true }) },
      ]);
    },
    [keeper, setWatchLater],
  );

  const toggleDuplicate = React.useCallback(
    (movie: MovieOut) => {
      if (!keeper || merging || movie.id === keeper.id) return;
      setMarked((prev) =>
        prev.some((m) => m.id === movie.id) ? prev.filter((m) => m.id !== movie.id) : [...prev, movie],
      );
    },
    [keeper, merging],
  );

  const isMarked = React.useCallback((movieId: string) => marked.some((m) => m.id === movieId), [marked]);

  const runMerge = React.useCallback(() => {
    if (!keeper || marked.length === 0 || merging) return;
    const preview = marked.slice(0, 3).map((m) => `- ${m.title}`).join('\n');
    const more = marked.length > 3 ? `\n- and ${marked.length - 3} more` : '';
    Alert.alert(
      marked.length === 1 ? 'Merge duplicate?' : `Merge ${marked.length} duplicates?`,
      `Keeping:\n${keeper.title}\n\nMerging in and removing:\n${preview}${more}`,
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Merge',
          onPress: async () => {
            setMerging(true);
            const failed: string[] = [];
            for (const dup of marked) {
              try {
                await client.mergeDuplicateMovie(keeper.id, dup.id);
              } catch (e: any) {
                failed.push(`${dup.title}: ${e?.message || 'unknown error'}`);
              }
            }
            setMerging(false);
            for (const k of MOVIE_LIST_KEYS) queryClient.invalidateQueries({ queryKey: [k] });
            queryClient.invalidateQueries({ queryKey: ['movie', keeper.id] });
            reset();
            if (failed.length) {
              Alert.alert(
                `Merged ${marked.length - failed.length} of ${marked.length}`,
                failed.slice(0, 5).join('\n\n'),
              );
            }
          },
        },
      ],
    );
  }, [keeper, marked, merging, client, reset, queryClient]);

  const value = React.useMemo(
    () => ({ keeper, isSelecting: !!keeper, isMarked, openActions, toggleDuplicate }),
    [keeper, isMarked, openActions, toggleDuplicate],
  );

  return (
    <Ctx.Provider value={value}>
      {children}
      {keeper ? (
        <View style={styles.banner} pointerEvents="box-none">
          <View style={styles.bannerInner}>
            <Text style={styles.bannerText} numberOfLines={2}>
              {marked.length === 0
                ? `Tap every duplicate of "${keeper.title}"`
                : `${marked.length} marked, keeping "${keeper.title}"`}
            </Text>
            {merging ? (
              <ActivityIndicator color={theme.fg} />
            ) : (
              <Pressable
                onPress={runMerge}
                disabled={marked.length === 0}
                style={[styles.bannerMerge, marked.length === 0 && styles.bannerMergeOff]}
                hitSlop={8}
              >
                <Text style={styles.bannerMergeText}>
                  {marked.length > 0 ? `Merge ${marked.length}` : 'Merge'}
                </Text>
              </Pressable>
            )}
            <Pressable onPress={reset} style={styles.bannerCancel} hitSlop={8} disabled={merging}>
              <Text style={styles.bannerCancelText}>Cancel</Text>
            </Pressable>
          </View>
        </View>
      ) : null}
    </Ctx.Provider>
  );
}

const styles = StyleSheet.create({
  banner: { position: 'absolute', left: 0, right: 0, bottom: 0, padding: 10 },
  bannerInner: {
    backgroundColor: theme.accent,
    borderRadius: 12,
    padding: 12,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  bannerText: { color: theme.fg, fontSize: 13, fontWeight: '600', flex: 1 },
  bannerMerge: { backgroundColor: theme.fg, borderRadius: 8, paddingVertical: 6, paddingHorizontal: 12 },
  bannerMergeOff: { opacity: 0.4 },
  bannerMergeText: { color: theme.accent, fontWeight: '800', fontSize: 13 },
  bannerCancel: {
    backgroundColor: 'rgba(0,0,0,0.3)',
    borderRadius: 8,
    paddingVertical: 6,
    paddingHorizontal: 12,
  },
  bannerCancelText: { color: theme.fg, fontWeight: '700', fontSize: 13 },
});
