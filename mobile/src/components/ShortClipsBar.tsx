// Pasek nad lista scen osoby i studia: ile krotkich klipow ukryto i jak je pokazac.
// Krotkie (ponizej 10 min) to glownie skroty studiow z xhamster, xnxx i xvideos; na stronach
// osob z kanonem 20% scen, a tylko co dziesiata z nich jest w TPDB/StashDB (zgloszenia
// 18441641, 50030e53, 5.11.2026). Domyslnie ukryte, jednym dotknieciem wracaja.
import React from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';
import { theme } from '../theme';

export const SHORT_CLIP_SEC = 600;
/** Zakladka Filmy: ponizej tego to pojedyncze sceny z mangoporn/pandamovies (2026-11-07). */
export const SHORT_MOVIE_SEC = 2400;

export function ShortClipsBar({
  hidden,
  onShow,
  what = ['short clip', 'short clips'],
  minutes = SHORT_CLIP_SEC / 60,
}: {
  hidden: number;
  onShow: () => void;
  /** [liczba pojedyncza, mnoga] */
  what?: [string, string];
  minutes?: number;
}) {
  if (hidden <= 0) return null;
  const label = hidden >= 10000 ? '10000+' : String(hidden);
  return (
    <Pressable onPress={onShow} hitSlop={6} accessibilityRole="button" style={styles.row}>
      <Text style={styles.text}>
        {label} {hidden === 1 ? what[0] : what[1]} under {minutes} min hidden
      </Text>
      <Text style={styles.action}>Show</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 },
  text: { color: theme.muted, fontSize: 13, flexShrink: 1 },
  action: { color: theme.accentText, fontSize: 13, fontWeight: '700', marginLeft: 12 },
});
