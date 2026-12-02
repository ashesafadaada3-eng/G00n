// Lista performerów + tap → PerformerScenes.
// Domyślny order: scene_count desc (najpierw popularni); search po name_normalized.
import { useNavigation, useRoute } from '@react-navigation/native';
import type { RouteProp } from '@react-navigation/native';
import { formatCount } from '../lib/formatCount';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQuery } from '@tanstack/react-query';
import React, { useState } from 'react';
import {
  ActivityIndicator,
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
import { SearchInput, SegmentTabs, Toolbar } from '../ui';
import type { CupBucket, PerformerCount } from '../types';

type Order = 'scene_count' | 'name';
type Breasts = 'natural' | 'fake';

// Filtr biustu (22.11.2026): przedzialy miseczek jak w API (app/normalize/breasts.py) i rodzaj.
// Rozmiar podaja TPDB i StashDB, maja go prawie wszystkie popularne modelki, a mniej znane
// czesto nie, wiec filtr chowa te bez danych.
const CUP_CHIPS: { key: CupBucket; label: string }[] = [
  { key: 'ab', label: 'A-B' },
  { key: 'cd', label: 'C-D' },
  { key: 'ddf', label: 'DD-F' },
  { key: 'g', label: 'G+' },
];
const BREAST_CHIPS: { key: Breasts; label: string }[] = [
  { key: 'natural', label: 'natural' },
  { key: 'fake', label: 'enhanced' },
];

export function PerformersScreen() {
  const client = useClient();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'Performers'>>();
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [order, setOrder] = useState<Order>('scene_count');
  const [cups, setCups] = useState<CupBucket[]>([]);
  const [breasts, setBreasts] = useState<Breasts | null>(null);
  const filtered = cups.length > 0 || breasts !== null;
  const route = useRoute<RouteProp<RootStackParamList, 'Performers'>>();
  const vertical = route.params?.vertical;

  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 350);
    return () => clearTimeout(t);
  }, [q]);

  const { data, isLoading, error, refetch, isRefetching } = useQuery({
    queryKey: ['performers', debouncedQ, order, vertical ?? null, cups, breasts],
    queryFn: () =>
      client.listPerformers({
        q: debouncedQ || undefined,
        order,
        per_page: 200,
        vertical,
        cup: cups.length ? cups : undefined,
        breasts: breasts ?? undefined,
      }),
  });

  const toggleCup = (key: CupBucket) =>
    setCups((cur) => (cur.includes(key) ? cur.filter((k) => k !== key) : [...cur, key]));

  return (
    <View style={styles.container}>
      {/* Jeden wiersz (2026-09-15): pole i przełącznik sortowania obok siebie. Wcześniej
          pod nagłówkiem była druga etykieta z licznikiem, podpowiedź, pole i osobny
          wiersz Top/A-Z, czyli cztery linie przed listą. */}
      <Toolbar>
        <SearchInput value={q} onChangeText={setQ} placeholder="search performer…" />
        <SegmentTabs
          style={styles.order}
          tabs={[
            { key: 'scene_count', label: 'Top' },
            { key: 'name', label: 'A-Z' },
          ]}
          value={order}
          onChange={setOrder}
        />
      </Toolbar>

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        style={styles.filterScroll}
        contentContainerStyle={styles.filterRow}
        keyboardShouldPersistTaps="handled"
      >
        <Text style={styles.filterLabel}>cup</Text>
        {CUP_CHIPS.map((c) => (
          <FilterChip
            key={c.key}
            label={c.label}
            on={cups.includes(c.key)}
            onPress={() => toggleCup(c.key)}
          />
        ))}
        <View style={styles.filterSep} />
        {BREAST_CHIPS.map((c) => (
          <FilterChip
            key={c.key}
            label={c.label}
            on={breasts === c.key}
            onPress={() => setBreasts((cur) => (cur === c.key ? null : c.key))}
          />
        ))}
      </ScrollView>

      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

      <FlatList
        data={data?.items ?? []}
        keyExtractor={(p) => p.id}
        renderItem={({ item }) => (
          <PerformerRow
            performer={item}
            onPress={() =>
              navigation.navigate('PerformerScenes', {
                id: item.id,
                name: item.canonical_name,
                vertical,
              })
            }
          />
        )}
        refreshing={isRefetching}
        onRefresh={refetch}
        ListEmptyComponent={
          !isLoading ? (
            <Text style={styles.emptyText}>
              {filtered ? 'no performers with this size' : 'no performers'}
            </Text>
          ) : null
        }
        contentContainerStyle={{ paddingBottom: 24 }}
      />
    </View>
  );
}

function FilterChip({ label, on, onPress }: { label: string; on: boolean; onPress: () => void }) {
  return (
    <Pressable
      onPress={onPress}
      hitSlop={4}
      accessibilityRole="button"
      accessibilityState={{ selected: on }}
      style={({ pressed }) => [styles.chip, on && styles.chipOn, pressed && styles.chipPressed]}
    >
      <Text style={[styles.chipText, on && styles.chipTextOn]}>{label}</Text>
    </Pressable>
  );
}

function cupLabel(p: PerformerCount): string | null {
  if (!p.cup_size) return null;
  return `${p.band_size ?? ''}${p.cup_size}`;
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  const first = parts[0][0] ?? '';
  const last = parts.length > 1 ? parts[parts.length - 1][0] ?? '' : '';
  return (first + last).toUpperCase() || '?';
}

function PerformerRow({
  performer,
  onPress,
}: {
  performer: PerformerCount;
  onPress: () => void;
}) {
  return (
    <Pressable
      style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
      onPress={onPress}
    >
      <View style={styles.avatar}>
        <Text style={styles.avatarText}>{initials(performer.canonical_name)}</Text>
      </View>
      <View style={styles.rowContent}>
        <Text style={styles.rowTitle} numberOfLines={1}>
          {performer.canonical_name}
        </Text>
        <View style={styles.rowMetaRow}>
          <Text style={styles.rowCount}>
            {formatCount(performer.scene_count)} {performer.scene_count === 1 ? 'scene' : 'scenes'}
          </Text>
          {performer.gender ? (
            <View style={styles.genderPill}>
              <Text style={styles.genderPillText}>{performer.gender}</Text>
            </View>
          ) : null}
          {cupLabel(performer) ? (
            <Text style={styles.rowCup}>
              {cupLabel(performer)}
              {performer.breast_type === 'fake' ? ' enhanced' : performer.breast_type === 'natural' ? ' natural' : ''}
            </Text>
          ) : null}
        </View>
      </View>
      <Text style={styles.chevron}>›</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 16, paddingTop: 12 },

  order: { flex: 0, width: 124 },

  filterScroll: { flexGrow: 0, marginBottom: 10 },
  filterRow: { alignItems: 'center', gap: 6, paddingRight: 8 },
  filterLabel: { color: theme.muted, fontSize: 12, marginRight: 2 },
  filterSep: { width: 1, height: 18, backgroundColor: theme.border, marginHorizontal: 4 },
  chip: {
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 11,
    paddingVertical: 5,
    backgroundColor: theme.card,
  },
  chipOn: { backgroundColor: `${theme.accent}33`, borderColor: theme.accent },
  chipPressed: { opacity: 0.7 },
  chipText: { color: theme.muted, fontSize: 13, fontWeight: '600' },
  chipTextOn: { color: theme.fg },

  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 12,
    marginBottom: 10,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.2,
    shadowRadius: 4,
    elevation: 3,
  },
  rowPressed: { backgroundColor: theme.bgElevated, borderColor: theme.borderFocus },
  avatar: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: theme.bgElevated,
    borderColor: theme.border,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: {
    color: theme.accentGlow,
    fontWeight: '800',
    fontSize: 13,
    letterSpacing: 0.5,
  },
  rowContent: { flex: 1 },
  rowTitle: { color: theme.fg, fontWeight: '700', fontSize: 16, marginBottom: 4 },
  rowMetaRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  rowCount: { color: theme.muted, fontSize: 13 },
  rowCup: { color: theme.muted, fontSize: 12 },
  genderPill: {
    backgroundColor: `${theme.accentSecondary}1F`,
    borderColor: `${theme.accentSecondary}55`,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 8,
    paddingVertical: 2,
  },
  genderPillText: {
    color: theme.accentSecondary,
    fontSize: 11,
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: 0.6,
  },
  chevron: {
    color: theme.mutedDim,
    fontSize: 22,
    fontWeight: '300',
  },

  emptyText: { color: theme.muted, textAlign: 'center', marginTop: 48, fontSize: 16 },
  error: { color: theme.bad, padding: 16 },
});
