// Movie poster card, 2:3 aspect poster + title + year/studio meta.
// Współdzielona przez MoviesScreen (grid) i PerformerScenes (Movies tab).
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { Image } from 'expo-image';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { useMovieActions } from '../MovieActionsContext';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import type { MovieOut } from '../types';

export function MoviePosterCard({
  movie,
  isNew = false,
  onPress,
  onLongPress,
}: {
  movie: MovieOut;
  isNew?: boolean;
  onPress: () => void;
  /** Zamiast menu akcji (np. zdjecie z listy Watch later). */
  onLongPress?: () => void;
}) {
  const studio = movie.studio?.name;
  // Przytrzymanie: scalanie duplikatow (MovieActionsContext). W trybie wyboru tap
  // zaznacza i odznacza zamiast otwierac film; karta zachowywana nie reaguje.
  const actions = useMovieActions();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  const isKeeper = actions?.keeper?.id === movie.id;
  const marked = actions?.isMarked(movie.id) ?? false;
  const selecting = !!actions?.isSelecting;
  const handlePress = () => {
    if (selecting) {
      if (!isKeeper) actions?.toggleDuplicate(movie);
      return;
    }
    onPress();
  };
  // Watched indicator (parytet ze ScenesScreen): finished=true → dim posteru +
  // ✓ badge w prawym górnym. Pośredni progress bez dim'a (user może wrócić).
  // bug-report b207ff17 2026-05-26.
  const dim = movie.finished === true;
  const progressPct =
    !dim && movie.position_sec && movie.duration_sec && movie.duration_sec > 0
      ? Math.min(100, Math.round((movie.position_sec / movie.duration_sec) * 100))
      : 0;
  return (
    <Pressable
      style={styles.card}
      onPress={handlePress}
      onLongPress={onLongPress ?? (actions ? () => actions.openActions(movie) : undefined)}
      delayLongPress={350}
    >
      <View
        style={[
          styles.posterWrap,
          selecting && !isKeeper && !marked && styles.posterSelectable,
          marked && styles.posterMarked,
          isKeeper && styles.posterKeeper,
        ]}
      >
        {movie.poster_url ? (
          <Image
            source={{ uri: movie.poster_url }}
            style={[styles.poster, dim && styles.posterDimmed]}
            contentFit="cover"
          />
        ) : (
          <View style={[styles.poster, styles.posterPlaceholder, dim && styles.posterDimmed]}>
            <Text style={styles.posterPlaceholderText}>{movie.title}</Text>
          </View>
        )}
        {isKeeper || marked ? (
          <View style={[styles.dupBadge, isKeeper && styles.keepBadge]}>
            <Text style={[styles.dupBadgeText, isKeeper && styles.keepBadgeText]}>
              {isKeeper ? 'KEEP' : 'DUPLICATE'}
            </Text>
          </View>
        ) : null}
        {isNew && !isKeeper && !marked ? (
          <View style={styles.newBadge}>
            <Text style={styles.newBadgeText}>NEW</Text>
          </View>
        ) : null}
        {dim ? (
          <View style={styles.watchedBadge}>
            <Text style={styles.watchedBadgeText}>✓</Text>
          </View>
        ) : null}
        {/* Play prosto z plakatu (zgloszenie 1dbb5722, jak na kafelkach scen): film otwiera
            sie i od razu gra pierwszy link, czyli najszybszy dla tego telefonu. Tap poza ▶ =
            szczegoly. Ukryte w trybie wyboru duplikatow. */}
        {!selecting ? (
          <Pressable
            style={styles.playBtn}
            hitSlop={6}
            onPress={() => navigation.navigate('MovieDetail', { id: movie.id, autoplay: true })}
            accessibilityLabel={`Play ${movie.title}`}
          >
            <Text style={styles.playBtnIcon}>▶</Text>
          </Pressable>
        ) : null}
        {progressPct > 0 ? (
          <View style={styles.progressBg}>
            <View style={[styles.progressFg, { width: `${progressPct}%` }]} />
          </View>
        ) : null}
      </View>
      <Text style={[styles.title, dim && styles.titleDimmed]} numberOfLines={2}>
        {movie.title}
      </Text>
      <Text style={styles.meta} numberOfLines={1}>
        {movie.release_year ?? '—'}
        {studio ? ` · ${studio}` : ''}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  card: { flex: 1, marginBottom: 14 },
  posterWrap: {
    aspectRatio: 2 / 3,
    backgroundColor: theme.card,
    borderRadius: 10,
    overflow: 'hidden',
    position: 'relative',
  },
  poster: { width: '100%', height: '100%' },
  posterPlaceholder: { alignItems: 'center', justifyContent: 'center', padding: 12 },
  posterPlaceholderText: { color: theme.muted, fontSize: 12, textAlign: 'center' },
  newBadge: {
    position: 'absolute',
    top: 8,
    left: 8,
    backgroundColor: theme.accent,
    borderRadius: 4,
    paddingHorizontal: 6,
    paddingVertical: 2,
  },
  newBadgeText: { color: theme.fg, fontSize: 9, fontFamily: fonts.mono, fontWeight: '700', letterSpacing: 0.6 },
  posterDimmed: { opacity: 0.45 },
  playBtn: {
    position: 'absolute',
    right: 8,
    bottom: 10,
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: 'rgba(0,0,0,0.55)',
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.6)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  playBtnIcon: { color: '#fff', fontSize: 15, marginLeft: 2 },
  posterSelectable: { borderWidth: 2, borderColor: theme.accentText, opacity: 0.85 },
  posterMarked: { borderWidth: 2, borderColor: theme.fg, opacity: 0.55 },
  posterKeeper: { borderWidth: 3, borderColor: theme.accent, opacity: 1 },
  dupBadge: {
    position: 'absolute',
    top: 8,
    left: 8,
    backgroundColor: theme.accent,
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 4,
  },
  dupBadgeText: { color: theme.fg, fontSize: 9, fontWeight: '800', letterSpacing: 0.6 },
  keepBadge: { backgroundColor: theme.fg },
  keepBadgeText: { color: theme.accent },
  watchedBadge: {
    position: 'absolute',
    bottom: 8,
    right: 8,
    backgroundColor: 'rgba(0,0,0,0.7)',
    borderRadius: 999,
    width: 22,
    height: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  watchedBadgeText: { color: theme.fg, fontSize: 12, fontWeight: '700' },
  progressBg: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    height: 3,
    backgroundColor: 'rgba(0,0,0,0.5)',
  },
  progressFg: { height: 3, backgroundColor: theme.accent },
  title: { color: theme.fg, fontSize: 13, fontFamily: fonts.display, marginTop: 6, letterSpacing: -0.2 },
  titleDimmed: { color: theme.muted },
  meta: { color: theme.muted, fontSize: 10, fontFamily: fonts.mono, marginTop: 2, letterSpacing: 0.5, textTransform: 'uppercase' },
});
