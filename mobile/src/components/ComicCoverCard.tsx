// Okladka komiksu do siatek (Comics, Favorites, lista tagu i artysty), 26.11.2026.
// Okladki pobiera telefon wprost ze strony komiksu (bez proxy, Referer niepotrzebny).
import { Image } from 'expo-image';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { fonts, theme } from '../theme';
import type { ComicCard } from '../types';

export function ComicCoverCard({
  comic,
  onPress,
  onLongPress,
}: {
  comic: ComicCard;
  onPress: () => void;
  onLongPress?: () => void;
}) {
  const p = comic.progress;
  const reading = !!p && !p.finished && p.chapter_position != null;
  const artist = comic.artists[0]?.name;
  return (
    <Pressable style={styles.card} onPress={onPress} onLongPress={onLongPress} delayLongPress={350}>
      <View style={styles.coverWrap}>
        {comic.cover_url ? (
          <Image source={{ uri: comic.cover_url }} style={styles.cover} contentFit="cover" recyclingKey={comic.id} />
        ) : (
          <View style={[styles.cover, styles.placeholder]}>
            <Text style={styles.placeholderText} numberOfLines={4}>
              {comic.title}
            </Text>
          </View>
        )}
        {comic.chapter_count > 1 ? (
          <View style={styles.badge}>
            <Text style={styles.badgeText}>{comic.chapter_count} ch</Text>
          </View>
        ) : null}
        {reading ? (
          <View style={styles.readingBadge}>
            <Text style={styles.readingText}>
              ch {(p!.chapter_position ?? 0) + 1} · p {p!.page_index + 1}
            </Text>
          </View>
        ) : p?.finished ? (
          <View style={styles.doneBadge}>
            <Text style={styles.doneText}>✓</Text>
          </View>
        ) : null}
      </View>
      <Text style={styles.title} numberOfLines={2}>
        {comic.title}
      </Text>
      {artist ? (
        <Text style={styles.meta} numberOfLines={1}>
          {artist}
        </Text>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  card: { flex: 1, marginBottom: 14, maxWidth: '33.3%' },
  coverWrap: {
    aspectRatio: 0.7,
    borderRadius: 8,
    overflow: 'hidden',
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: theme.border,
  },
  cover: { width: '100%', height: '100%' },
  placeholder: { alignItems: 'center', justifyContent: 'center', padding: 6 },
  placeholderText: { color: theme.muted, fontSize: 11, textAlign: 'center' },
  badge: {
    position: 'absolute',
    right: 4,
    top: 4,
    backgroundColor: 'rgba(0,0,0,0.65)',
    borderRadius: 6,
    paddingHorizontal: 5,
    paddingVertical: 1,
  },
  badgeText: { color: theme.fg, fontSize: 10, fontFamily: fonts.mono },
  readingBadge: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: 'rgba(178,58,72,0.85)',
    paddingVertical: 2,
  },
  readingText: { color: theme.fg, fontSize: 10, textAlign: 'center', fontFamily: fonts.mono },
  doneBadge: {
    position: 'absolute',
    left: 4,
    top: 4,
    backgroundColor: 'rgba(0,0,0,0.65)',
    borderRadius: 10,
    width: 20,
    height: 20,
    alignItems: 'center',
    justifyContent: 'center',
  },
  doneText: { color: theme.good, fontSize: 12, fontWeight: '700' },
  title: { color: theme.fg, fontSize: 12, fontFamily: fonts.display, marginTop: 5, letterSpacing: -0.2 },
  meta: { color: theme.muted, fontSize: 10, fontFamily: fonts.mono, marginTop: 1, letterSpacing: 0.4, textTransform: 'uppercase' },
});
