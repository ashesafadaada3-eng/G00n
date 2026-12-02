// Bottom-sheet wybór jakości po resolve. Sortuje malejąco po pikselach (4K > 1080 > 720 > ...).
// Single quality → caller pomija modal i odpala od razu.
import React from 'react';
import {
  Pressable,
  StyleSheet,
  Text,
} from 'react-native';
import { byQualityDesc, qualityToInt } from '../lib/hosterCommon';
import { theme } from '../theme';
import { BottomSheet } from '../ui';
import type { DefaultQuality } from '../storage';
import type { StreamLink } from '../types';

export function sortByQualityDesc(links: StreamLink[]): StreamLink[] {
  return [...links].sort(byQualityDesc);
}

/**
 * Wybierz link pasujący do domyślnej jakości usera; `null` → pokaż picker (auto, brak
 * dopasowania, albo same nieznane jakości). Reguła: największa wysokość <= target;
 * gdy nic <= target (wszystkie wyższe) → najbliższa. 'lowest' → najmniejsza dodatnia.
 * Linki o nieznanej wysokości (qualityToInt=0) pomijamy gdy jest jakikolwiek znany, żeby
 * nieopisany link nie udawał wybranej jakości. NIE dotyczy movie parts (tam preserveOrder).
 */
export function pickByDefaultQuality(
  links: StreamLink[],
  pref: DefaultQuality,
): StreamLink | null {
  if (pref === 'auto' || links.length === 0) return null;
  const known = links
    .map((l) => ({ l, px: qualityToInt(l.quality) }))
    .filter((x) => x.px > 0);
  if (known.length === 0) return null;
  if (pref === 'lowest') {
    return known.reduce((a, b) => (b.px < a.px ? b : a)).l;
  }
  const target = pref;
  const atOrBelow = known.filter((x) => x.px <= target);
  if (atOrBelow.length > 0) {
    return atOrBelow.reduce((a, b) => (b.px > a.px ? b : a)).l; // największa <= target
  }
  return known.reduce((a, b) =>
    Math.abs(b.px - target) < Math.abs(a.px - target) ? b : a,
  ).l; // wszystkie wyższe → najbliższa
}

export function PlaybackQualityModal({
  visible,
  links,
  onSelect,
  onCancel,
  title = 'Select quality',
  /**
   * preserveOrder=true → nie sortuj (zachowaj kolejność z `links`). Używane dla
   * paradisehill multipart picker gdzie chcemy Part 1..N rosnąco, nie po "quality"
   * (qualityToInt("Part 35")=35 sortowałby części od końca).
   */
  preserveOrder = false,
}: {
  visible: boolean;
  links: StreamLink[];
  onSelect: (link: StreamLink) => void;
  onCancel: () => void;
  title?: string;
  preserveOrder?: boolean;
}) {
  const sorted = React.useMemo(
    () => (preserveOrder ? links : sortByQualityDesc(links)),
    [links, preserveOrder],
  );

  return (
    <BottomSheet
      visible={visible}
      onRequestClose={onCancel}
      title={title}
      footer={
        <Pressable style={styles.cancel} onPress={onCancel}>
          <Text style={styles.cancelText}>Cancel</Text>
        </Pressable>
      }
    >
      {/* Lista przewija się w arkuszu: paradisehill movie może mieć 35+ parts (bug-report
          2ebd0690 2026-06-07). Wcześniej stałe maxHeight 380 + tytuł + Cancel nie mieściło
          się w poziomie, a tablety startują w poziomie od 0.4.4. */}
      {sorted.map((link, i) => {
        const px = qualityToInt(link.quality);
        return (
          <Pressable
            key={`${link.stream_url || link.embed_url}-${i}`}
            style={styles.row}
            onPress={() => onSelect(link)}
          >
            <Text style={styles.rowQuality}>
              {link.quality || 'unknown'}
            </Text>
            <Text style={styles.rowMeta}>
              {px >= 144 ? `${px}p` : ''}
              {link.type ? ` · ${shortType(link.type)}` : ''}
            </Text>
          </Pressable>
        );
      })}
    </BottomSheet>
  );
}

function shortType(t: string): string {
  const low = t.toLowerCase();
  if (low.includes('mp4') || low === 'direct') return 'mp4';
  if (low.includes('mpegurl') || low.includes('m3u8')) return 'hls';
  if (low.includes('dash')) return 'dash';
  if (low.includes('webm')) return 'webm';
  return t;
}

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 8,
    padding: 14,
    marginBottom: 8,
  },
  rowQuality: { color: theme.fg, fontSize: 16, fontWeight: '600' },
  rowMeta: { color: theme.muted, fontSize: 13 },
  cancel: {
    padding: 12,
    alignItems: 'center',
  },
  cancelText: { color: theme.muted, fontSize: 14 },
});
