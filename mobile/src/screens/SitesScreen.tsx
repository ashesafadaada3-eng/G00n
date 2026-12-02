// Lista tube źródeł, top-level tab obok Scenes/Movies. Tap → SiteScenes.
// Bug-report 2026-05-24 (ea6f05f9): user chce wybierać "pages" obok Scenes
// i Movies, widzieć najnowsze sceny z konkretnego scrapowanego site'u.
//
// Layout: chip-grid analogiczny do TagsScreen, krótkie nazwy (domena.tld)
// plus scene_count + relative-time "Xh temu" scraped, jeśli świeży.
import { Image } from 'expo-image';
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React, { useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useClient } from '../ClientContext';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import { CardModal, IconButton, SCREEN_PAD_H, SCREEN_PAD_TOP, SearchInput, SettingsButton, SheetModal, Toolbar } from '../ui';
import { usePersistedState } from '../lib/persistedState';
import { useTip } from '../lib/tips';
import type { SourceOut, SourceRating } from '../types';
import { useAutoHideOnScroll, useBottomBarInset, useScrollTopListener } from '../lib/bottomBar';

type Order = 'popular' | 'recent' | 'rated' | 'name';

const ORDER_OPTIONS: { value: Order; label: string; hint: string }[] = [
  { value: 'popular', label: 'Most scenes', hint: 'biggest catalogues first' },
  { value: 'recent', label: 'Recently updated', hint: 'freshest scrape first' },
  { value: 'rated', label: 'Best rated', hint: 'by the star rating' },
  { value: 'name', label: 'Name', hint: 'A to Z' },
];
const DEFAULT_SITES_FILTER = { order: 'popular' as Order };

export function SitesScreen() {
  const client = useClient();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'Scenes'>>();
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  // Sortowanie w arkuszu pod ikona, jak filtry na Scenes i Movies, zapamietane
  // miedzy sesjami (uwaga 2026-09-07: Top/Recent wisialo osobnym wierszem).
  const [sitesFilter, setSitesFilter] = usePersistedState('filters_sites', DEFAULT_SITES_FILTER);
  const order = sitesFilter.order;
  const [sortOpen, setSortOpen] = useState(false);
  // Źródło którego rozkład oceny pokazujemy w modalu (tap w gwiazdki).
  const [detail, setDetail] = useState<SourceOut | null>(null);
  const firstSiteRef = React.useRef<View>(null);
  const listRef = React.useRef<FlatList<SourceOut>>(null);
  useScrollTopListener(
    React.useCallback(() => listRef.current?.scrollToOffset({ offset: 0, animated: true }), []),
  );
  const bottomInset = useBottomBarInset();
  const onListScroll = useAutoHideOnScroll();

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  const { data, isLoading, error, refetch, isRefetching } = useQuery({
    queryKey: ['sources'],
    queryFn: () => client.listSources(),
    staleTime: 60_000,
  });

  // Przypiete strony (prosba z apki 2026-09-02): dlugie nacisniecie przypina albo
  // odpina, przypiete ida na gore listy w tej samej kolejnosci co reszta. Po stronie
  // serwera jak inne ulubione, wiec przechodza kodem synchronizacji.
  const qc = useQueryClient();
  const favQuery = useQuery({
    queryKey: ['favorite-sites'],
    queryFn: () => client.listFavoriteSites(),
    staleTime: 60_000,
  });
  const pinned = useMemo(() => new Set(favQuery.data?.items ?? []), [favQuery.data?.items]);
  const togglePin = useMutation({
    mutationFn: async (origin: string): Promise<void> => {
      if (pinned.has(origin)) await client.removeFavoriteSite(origin);
      else await client.addFavoriteSite(origin);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['favorite-sites'] }),
  });

  // Ukryte strony (zgloszenie 3910b19b): znikaja z tej listy, a z list scen znikaja sceny,
  // ktore maja zrodla tylko z ukrytych stron. Na serwerze, razem z reszta "Hidden content",
  // odkrywanie w Settings, Hidden content.
  const blQuery = useQuery({
    queryKey: ['blacklist'],
    queryFn: () => client.listBlacklist(),
    staleTime: 60_000,
  });
  const hidden = useMemo(() => new Set(blQuery.data?.sites ?? []), [blQuery.data?.sites]);
  const hideSite = useMutation({
    mutationFn: (origin: string) => (hidden.has(origin) ? client.unhideSite(origin) : client.hideSite(origin)),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['blacklist'] });
      qc.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
      qc.invalidateQueries({ queryKey: ['scene'], refetchType: 'none' });
    },
    onError: (e) => Alert.alert('Could not hide the site', e instanceof Error ? e.message : String(e)),
  });
  const openMenu = (item: SourceOut) => {
    const isPinned = pinned.has(item.origin);
    Alert.alert(prettySiteName(item.display_name), undefined, [
      { text: isPinned ? 'Unpin' : 'Pin to top', onPress: () => togglePin.mutate(item.origin) },
      hidden.has(item.origin)
        ? { text: 'Show in my feed again', onPress: () => hideSite.mutate(item.origin) }
        : { text: 'Hide from my feed', style: 'destructive', onPress: () => hideSite.mutate(item.origin) },
      { text: 'Cancel', style: 'cancel' },
    ]);
  };

  // Sort + filter client-side, lista ma <50 entries, nie warto roundtripować.
  // Backend zwraca pre-sorted po scene_count DESC, więc dla 'popular' kolejność
  // zachowana. Dla 'recent' sortujemy po last_scraped_at DESC.
  const items = useMemo<SourceOut[]>(() => {
    // Ukryty serwis zostaje na liscie (na koncu, przygaszony): ukrycie zdejmuje go z feedu,
    // ale jego strona dalej dziala i stad mozna go przywrocic (zgloszenie 0597cd6d).
    const all = data?.items ?? [];
    const needle = debouncedQ.toLowerCase();
    const filtered = needle
      ? all.filter(
          (s) => s.display_name.toLowerCase().includes(needle) || s.sitetag.toLowerCase().includes(needle),
        )
      : all;
    let sorted = filtered;
    if (order === 'recent') {
      sorted = [...filtered].sort((a, b) => {
        if (!a.last_scraped_at && !b.last_scraped_at) return 0;
        if (!a.last_scraped_at) return 1;
        if (!b.last_scraped_at) return -1;
        return b.last_scraped_at.localeCompare(a.last_scraped_at);
      });
    } else if (order === 'rated') {
      sorted = [...filtered].sort(
        (a, b) => (b.rating?.stars ?? -1) - (a.rating?.stars ?? -1) || b.scene_count - a.scene_count,
      );
    } else if (order === 'name') {
      sorted = [...filtered].sort((a, b) =>
        prettySiteName(a.display_name).localeCompare(prettySiteName(b.display_name)),
      );
    }
    const visible = sorted.filter((s) => !hidden.has(s.origin));
    const hiddenOnes = sorted.filter((s) => hidden.has(s.origin));
    if (pinned.size === 0) return [...visible, ...hiddenOnes];
    return [
      ...visible.filter((s) => pinned.has(s.origin)),
      ...visible.filter((s) => !pinned.has(s.origin)),
      ...hiddenOnes,
    ];
  }, [data?.items, debouncedQ, order, pinned, hidden]);
  useTip('sites', firstSiteRef, { enabled: items.length > 0 });

  return (
    <View style={styles.container}>
      <Toolbar>
        <SearchInput value={q} onChangeText={setQ} placeholder="search site…" />
        <IconButton
          icon="sort-variant"
          accessibilityLabel="Sort"
          active={order !== 'popular'}
          onPress={() => setSortOpen(true)}
        />
        <SettingsButton />
      </Toolbar>
      <SortSheet
        visible={sortOpen}
        value={order}
        onSelect={(o) => {
          setSitesFilter({ order: o });
          setSortOpen(false);
        }}
        onClose={() => setSortOpen(false)}
      />
      {favQuery.data && pinned.size === 0 && hidden.size === 0 ? (
        <Text style={styles.hint}>long-press a site to pin it or hide it</Text>
      ) : null}
      {hidden.size > 0 ? (
        <Pressable onPress={() => navigation.navigate('Blacklist')} hitSlop={6}>
          <Text style={styles.hint}>
            {hidden.size} {hidden.size === 1 ? 'site' : 'sites'} hidden from your feed, tap to manage
          </Text>
        </Pressable>
      ) : null}

      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      <FlatList
        ref={listRef}
        data={items}
        keyExtractor={(s) => s.origin}
        onScroll={onListScroll}
        scrollEventThrottle={16}
        numColumns={2}
        columnWrapperStyle={styles.gridRow}
        renderItem={({ item, index }) => {
          const chip = (
            <SiteChip
              source={item}
              iconUrl={absoluteUrl(client.baseUrl, item.icon_url)}
              pinned={pinned.has(item.origin)}
              hidden={hidden.has(item.origin)}
              onPress={() =>
                navigation.navigate('SiteScenes', {
                  origin: item.origin,
                  name: prettySiteName(item.display_name),
                })
              }
              onLongPress={() => openMenu(item)}
              onShowRating={() => setDetail(item)}
            />
          );
          // Pierwszy serwis w ramce z refem: na niego wskazuje podpowiedz 'sites'.
          return index === 0 ? (
            <View ref={firstSiteRef} collapsable={false} style={styles.firstSite}>
              {chip}
            </View>
          ) : (
            chip
          );
        }}
        refreshing={isRefetching}
        onRefresh={refetch}
        ListEmptyComponent={
          !isLoading ? <Text style={styles.emptyText}>no sites</Text> : null
        }
        contentContainerStyle={{ paddingBottom: bottomInset }}
      />

      <RatingModal source={detail} onClose={() => setDetail(null)} />
    </View>
  );
}

function SortSheet({
  visible,
  value,
  onSelect,
  onClose,
}: {
  visible: boolean;
  value: Order;
  onSelect: (o: Order) => void;
  onClose: () => void;
}) {
  return (
    <SheetModal visible={visible} onRequestClose={onClose}>
        <View style={styles.sheet}>
          <Text style={styles.sheetTitle}>Sort sites</Text>
          {ORDER_OPTIONS.map((opt) => {
            const active = opt.value === value;
            return (
              <Pressable
                key={opt.value}
                style={({ pressed }) => [styles.sortRow, pressed && { opacity: 0.7 }]}
                onPress={() => onSelect(opt.value)}
                accessibilityRole="radio"
                accessibilityState={{ selected: active }}
              >
                <View style={[styles.radio, active && styles.radioActive]} />
                <View style={{ flex: 1 }}>
                  <Text style={[styles.sortLabel, active && styles.sortLabelActive]}>{opt.label}</Text>
                  <Text style={styles.sortHint}>{opt.hint}</Text>
                </View>
              </Pressable>
            );
          })}
        </View>
    </SheetModal>
  );
}

/** Logo z backendu bywa wzgledne ('/static/...'), gdy BACKEND_PUBLIC_URL nie jest ustawiony. */
function absoluteUrl(base: string, raw: string | null | undefined): string | null {
  if (!raw) return null;
  return raw.startsWith('/') ? `${base}${raw}` : raw;
}

/** Logo strony albo pierwsza litera nazwy, gdy loga nie ma lub nie chce sie wczytac. */
function SiteLogo({ url, name }: { url: string | null; name: string }) {
  const [failed, setFailed] = useState(false);
  React.useEffect(() => setFailed(false), [url]);
  if (url && !failed) {
    return (
      <Image
        source={{ uri: url }}
        style={styles.logo}
        contentFit="contain"
        transition={120}
        cachePolicy="disk"
        onError={() => setFailed(true)}
      />
    );
  }
  return (
    <View style={[styles.logo, styles.logoFallback]}>
      <Text style={styles.logoLetter}>{(name.trim()[0] || '?').toUpperCase()}</Text>
    </View>
  );
}

// Lista Sites pokazuje display_name = domena (hqporner.com). User-report 18105d14:
// pozbyć się suffixów com/org/itp. Strip końcowego TLD → czysta nazwa.
function prettySiteName(name: string): string {
  return name.replace(/\.[a-z]{2,5}$/i, '').trim() || name;
}

function formatRelativeTime(iso: string | null): string | null {
  if (!iso) return null;
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return null;
  const diffSec = (Date.now() - ts) / 1000;
  if (diffSec < 60) return 'just now';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  const days = Math.floor(diffSec / 86400);
  if (days < 30) return `${days}d ago`;
  return null;
}

// Rząd gwiazdek 0-5. 0 = offline (czerwony label zamiast gwiazdek). Brak oceny → null.
function Stars({ value, size = 13 }: { value: number | null | undefined; size?: number }) {
  if (value == null) return <Text style={[styles.starsDim, { fontSize: size }]}>not rated</Text>;
  if (value <= 0) return <Text style={[styles.starsOffline, { fontSize: size }]}>● OFFLINE</Text>;
  const full = '★'.repeat(value);
  const empty = '☆'.repeat(5 - value);
  return (
    <Text style={[styles.starsRow, { fontSize: size }]}>
      <Text style={styles.starsFull}>{full}</Text>
      <Text style={styles.starsEmpty}>{empty}</Text>
    </Text>
  );
}

function SiteChip({
  source,
  iconUrl,
  pinned,
  hidden,
  onPress,
  onLongPress,
  onShowRating,
}: {
  source: SourceOut;
  iconUrl: string | null;
  pinned: boolean;
  hidden?: boolean;
  onPress: () => void;
  onLongPress: () => void;
  onShowRating: () => void;
}) {
  const rel = formatRelativeTime(source.last_scraped_at);
  const stars = source.rating?.stars;
  return (
    <Pressable
      style={({ pressed }) => [styles.chip, pinned && styles.chipPinned, hidden && styles.chipHidden, pressed && styles.chipPressed]}
      onPress={onPress}
      onLongPress={onLongPress}
      delayLongPress={350}
    >
      <View style={styles.chipTopRow}>
        <SiteLogo url={iconUrl} name={prettySiteName(source.display_name)} />
        <View style={styles.chipMain}>
          <Text style={styles.chipName} numberOfLines={1}>
            {pinned ? '★ ' : ''}
            {prettySiteName(source.display_name)}
          </Text>
          {hidden ? <Text style={styles.chipRel}>hidden from feed</Text> : rel ? <Text style={styles.chipRel}>{rel}</Text> : null}
        </View>
        <View style={styles.chipCountWrap}>
          <Text style={styles.chipCount}>{source.scene_count}</Text>
        </View>
      </View>
      <Pressable
        onPress={onShowRating}
        hitSlop={8}
        style={({ pressed }) => [styles.starsTap, pressed && { opacity: 0.6 }]}
      >
        <Stars value={stars} />
      </Pressable>
    </Pressable>
  );
}

function AxisBar({ label, value }: { label: string; value: number | null }) {
  const v = value ?? 0;
  const pct = Math.max(0, Math.min(100, (v / 5) * 100));
  return (
    <View style={styles.axisRow}>
      <Text style={styles.axisLabel}>{label}</Text>
      <View style={styles.axisTrack}>
        <View style={[styles.axisFill, { width: `${pct}%` }]} />
      </View>
      <Text style={styles.axisVal}>{value == null ? '—' : `${value}/5`}</Text>
    </View>
  );
}

const _PCT_LABELS: Record<string, string> = {
  thumb: 'Thumbnails',
  tag: 'Tags',
  perf: 'Performers',
  desc: 'Descriptions',
  studio: 'Studio',
  dur: 'Duration',
};

function RatingModal({ source: current, onClose }: { source: SourceOut | null; onClose: () => void }) {
  // Przy zamykaniu `source` jest juz null, a karta jeszcze gasnie: pokazujemy ostatni serwis.
  const lastRef = React.useRef(current);
  if (current) lastRef.current = current;
  const source = current ?? lastRef.current;
  const r: SourceRating | null | undefined = source?.rating;
  const pct = r?.components?.pct ?? {};
  const basis = r?.health_basis ?? r?.components?.health_basis;
  const attempts = r?.components?.pb_attempts_7d ?? 0;
  const successRate = r?.components?.pb_success_rate;
  return (
    <CardModal visible={!!current} onRequestClose={onClose}>
      <Pressable style={styles.modalBackdrop} onPress={onClose}>
        <Pressable style={styles.modalCard} onPress={() => {}}>
          <ScrollView>
            <Text style={styles.modalTitle}>{source ? prettySiteName(source.display_name) : ''}</Text>
            {!r ? (
              <Text style={styles.modalMuted}>Not rated yet, check back soon.</Text>
            ) : (
              <>
                <View style={styles.modalStarsBig}>
                  <Stars value={r.stars} size={22} />
                </View>
                <AxisBar label="Freshness" value={r.freshness} />
                <AxisBar label="Metadata" value={r.richness} />
                <AxisBar label="Plays" value={r.health} />

                <Text style={styles.modalSection}>Metadata coverage</Text>
                {Object.keys(_PCT_LABELS).map((k) => (
                  <View key={k} style={styles.pctRow}>
                    <Text style={styles.pctLabel}>{_PCT_LABELS[k]}</Text>
                    <Text style={styles.pctVal}>{pct[k] != null ? `${pct[k]}%` : '—'}</Text>
                  </View>
                ))}

                <Text style={styles.modalSection}>Playback</Text>
                <Text style={styles.modalMuted}>
                  {basis === 'telemetry'
                    ? `Measured from real playback: ${successRate ?? 0}% success over ${attempts} plays (7d).`
                    : 'Estimated from how this source streams (no playback data yet, collecting).'}
                </Text>
              </>
            )}
            <Pressable style={styles.modalClose} onPress={onClose}>
              <Text style={styles.modalCloseText}>Close</Text>
            </Pressable>
          </ScrollView>
        </Pressable>
      </Pressable>
    </CardModal>
  );
}

const styles = StyleSheet.create({
  firstSite: { flex: 1 },
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: SCREEN_PAD_H, paddingTop: SCREEN_PAD_TOP },

  sheet: {
    backgroundColor: theme.bgElevated,
    borderTopLeftRadius: 20,
    borderTopRightRadius: 20,
    paddingHorizontal: 20,
    paddingTop: 16,
    paddingBottom: 28,
    gap: 4,
  },
  sheetTitle: { color: theme.fg, fontSize: 18, fontWeight: '600', marginBottom: 8 },
  sortRow: { flexDirection: 'row', alignItems: 'center', gap: 14, paddingVertical: 10 },
  radio: {
    width: 18,
    height: 18,
    borderRadius: 9,
    borderWidth: 2,
    borderColor: theme.borderStrong,
  },
  radioActive: { borderColor: theme.accentText, backgroundColor: theme.accent },
  sortLabel: { color: theme.fg, fontSize: 15 },
  sortLabelActive: { color: theme.accentText, fontWeight: '600' },
  sortHint: { color: theme.mutedDim, fontSize: 12 },
  logo: { width: 30, height: 30, borderRadius: 7, backgroundColor: theme.bgElevated },
  logoFallback: {
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
    borderColor: theme.border,
  },
  logoLetter: { color: theme.muted, fontSize: 14, fontWeight: '700' },


  gridRow: { gap: 10, marginBottom: 10 },
  chip: {
    flex: 1,
    gap: 8,
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.18,
    shadowRadius: 3,
    elevation: 2,
  },
  chipTopRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  chipPressed: { borderColor: theme.borderFocus, backgroundColor: theme.bgElevated },
  chipPinned: { borderColor: theme.accent },
  chipHidden: { opacity: 0.45 },
  hint: { color: theme.mutedDim, fontSize: 11, marginBottom: 10 },
  chipMain: { flex: 1, gap: 2 },
  chipName: {
    color: theme.fg,
    fontWeight: '600',
    fontSize: 14,
  },
  chipRel: {
    color: theme.mutedDim,
    fontSize: 10,
  },
  chipCountWrap: {
    backgroundColor: `${theme.accentSecondary}1F`,
    borderColor: `${theme.accentSecondary}55`,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 8,
    paddingVertical: 2,
    minWidth: 36,
    alignItems: 'center',
  },
  chipCount: {
    color: theme.accentSecondary,
    fontSize: 12,
    fontWeight: '700',
  },

  emptyText: { color: theme.muted, textAlign: 'center', marginTop: 48, fontSize: 16 },
  error: { color: theme.bad, padding: 16 },

  starsTap: { alignSelf: 'flex-start', paddingVertical: 2, paddingRight: 8 },
  starsRow: { letterSpacing: 1 },
  starsFull: { color: '#f5c518' }, // złoto
  starsEmpty: { color: theme.mutedDim },
  starsDim: { color: theme.mutedDim, fontStyle: 'italic' },
  starsOffline: { color: theme.bad, fontWeight: '700', fontSize: 11 },

  // Przyciemnienie robi CardModal (animowane), tu tylko ulozenie karty.
  modalBackdrop: {
    flex: 1,
    justifyContent: 'center',
    padding: 24,
  },
  modalCard: {
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 16,
    padding: 18,
    maxHeight: '80%',
  },
  modalTitle: { color: theme.fg, fontSize: 20, fontWeight: '800', marginBottom: 8 },
  modalStarsBig: { marginBottom: 14 },
  modalSection: {
    color: theme.muted,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 1,
    fontWeight: '700',
    marginTop: 16,
    marginBottom: 8,
  },
  modalMuted: { color: theme.mutedDim, fontSize: 13, lineHeight: 18 },

  axisRow: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 8 },
  axisLabel: { color: theme.fg, fontSize: 13, width: 80 },
  axisTrack: {
    flex: 1,
    height: 8,
    backgroundColor: theme.bgElevated,
    borderRadius: 4,
    overflow: 'hidden',
  },
  axisFill: { height: 8, backgroundColor: theme.accent, borderRadius: 4 },
  axisVal: { color: theme.muted, fontSize: 12, width: 30, textAlign: 'right' },

  pctRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    paddingVertical: 3,
  },
  pctLabel: { color: theme.muted, fontSize: 13 },
  pctVal: { color: theme.fg, fontSize: 13, fontWeight: '600' },

  modalClose: {
    marginTop: 20,
    backgroundColor: theme.accent,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  modalCloseText: { color: theme.fg, fontWeight: '700', fontSize: 14 },
});
