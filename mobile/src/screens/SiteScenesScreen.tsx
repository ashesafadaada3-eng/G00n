// Sceny z konkretnego tube/source, listScenes z origin substring filter.
// Bug-report 2026-05-24 (ea6f05f9): top-level Sites browse → tap site → tutaj.
//
// Sort: release_date DESC żeby user dostał świeże publikacje na górze. Sceny bez
// release_date dryfują na koniec, to znany trade-off (patrz freshporno backfill
// 2026-05-23, 10390 scen miało null date).
//
// Infinite scroll bo niektóre tubey mają 100k+ scen (porntrex, xvideos).
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React, { useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  FlatList,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { SceneTile, sceneGridProps } from '../components/SceneTile';
import { useClient } from '../ClientContext';
import { usePreferences } from '../PreferencesContext';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import type { TagOut } from '../types';
import { IconButton, SCREEN_PAD_TOP, SearchInput, SheetModal, Toolbar } from '../ui';
import { PagedFooter, usePagedScenes } from '../lib/usePagedScenes';

export function SiteScenesScreen() {
  const client = useClient();
  const { gridColumns } = usePreferences();
  const navigation =
    useNavigation<NativeStackNavigationProp<RootStackParamList, 'SiteScenes'>>();
  const route = useRoute<RouteProp<RootStackParamList, 'SiteScenes'>>();
  const { origin, name } = route.params;
  // Bez naglowka nawigacji gorny margines bezpiecznego obszaru dokladamy sami (jak HomeScreen).
  const insets = useSafeAreaInsets();

  // Jeden wiersz zamiast dwoch (zgloszenia 5f107898, 0597cd6d): bez naglowka nawigacji,
  // strzalka wstecz w wierszu narzedzi, nazwe serwisu niesie podpowiedz wyszukiwarki.
  React.useLayoutEffect(() => {
    navigation.setOptions({ title: name, headerShown: false });
  }, [navigation, name]);

  // Ukrycie serwisu z feedu (0597cd6d): jego sceny znikaja z Scenes i list, chyba ze ta
  // sama scena jest tez na innym serwisie. Wlasna strona serwisu dalej dziala.
  const qc = useQueryClient();
  const blQuery = useQuery({
    queryKey: ['blacklist'],
    queryFn: () => client.listBlacklist(),
    staleTime: 60_000,
  });
  const isHidden = (blQuery.data?.sites ?? []).includes(origin);
  const toggleHidden = useMutation({
    mutationFn: () => (isHidden ? client.unhideSite(origin) : client.hideSite(origin)),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['blacklist'] });
      qc.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
    },
    onError: (e) => Alert.alert('Could not change it', e instanceof Error ? e.message : String(e)),
  });
  const onHidePress = () => {
    if (isHidden) {
      toggleHidden.mutate();
      return;
    }
    Alert.alert(
      `Hide ${name} from your feed?`,
      'Its scenes stop showing in Scenes and other lists, unless the same scene is also on another site. You can still open this site from Sites.',
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Hide', style: 'destructive', onPress: () => toggleHidden.mutate() },
      ],
    );
  };

  // Tag filter, user-report 2026-05-26 (43f81a46) "Przydałyby się kategorie na
  // stronach Sites". Multi-select AND (passed as comma-CSV do `tags` query).
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [filterOpen, setFilterOpen] = useState(false);
  // Szukanie w obrebie strony (2026-09-07): ten sam wiersz narzedzi co na Scenes.
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 350);
    return () => clearTimeout(t);
  }, [q]);

  const list = usePagedScenes(
    // Kopia przed sortowaniem: .sort() na stanie przestawiało kolejność tagów w miejscu.
    ['site-scenes', origin, [...selectedTags].sort().join(','), debouncedQ],
    {
      origin,
      q: debouncedQ || undefined,
      tags: selectedTags.length > 0 ? selectedTags : undefined,
      sort: 'release_date',
      // 0 = nie nakładaj progu długości. User wszedł JAWNIE w tę pozycję, więc
      // ukrywanie scen o nieznanej długości (w SQL NULL nie przechodzi `>= 60`)
      // wyglądało jak pusty albo zatrzymany serwis. Patrz komentarz w api.ts.
      min_duration_sec: 0,
    },
  );
  const { data, items, total, totalLabel, isLoading, error, refetch, isRefetching } = list;

  return (
    <View style={[styles.container, { paddingTop: insets.top + SCREEN_PAD_TOP }]}>
      <Toolbar>
        <IconButton icon="arrow-left" accessibilityLabel="Back" onPress={() => navigation.goBack()} />
        <SearchInput value={q} onChangeText={setQ} placeholder={`search ${name}…`} />
        <IconButton
          icon="tag-multiple-outline"
          accessibilityLabel="Filter by tags"
          active={selectedTags.length > 0}
          badge={selectedTags.length}
          onPress={() => setFilterOpen(true)}
        />
        {selectedTags.length > 0 ? (
          <IconButton icon="close" accessibilityLabel="Clear tags" onPress={() => setSelectedTags([])} />
        ) : null}
        <IconButton
          icon={isHidden ? 'eye-off' : 'eye-off-outline'}
          accessibilityLabel={isHidden ? 'Show this site in your feed' : 'Hide this site from your feed'}
          active={isHidden}
          onPress={onHidePress}
        />
      </Toolbar>
      {isHidden ? <Text style={styles.hiddenNote}>Hidden from your feed. Tap the eye to show it again.</Text> : null}

      <TagPickerModal
        visible={filterOpen}
        initialSelected={selectedTags}
        onApply={(next) => {
          setSelectedTags(next);
          setFilterOpen(false);
        }}
        onClose={() => setFilterOpen(false)}
      />

      {isLoading && <ActivityIndicator color={theme.fg} style={{ marginTop: 24 }} />}
      {error instanceof Error && <Text style={styles.error}>{error.message}</Text>}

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
              {totalLabel} {total === 1 ? 'scene' : 'scenes'} · sorted by release date
            </Text>
          ) : null
        }
        ListFooterComponent={<PagedFooter list={list} />}
        ListEmptyComponent={!isLoading ? <Text style={styles.muted}>no scenes</Text> : null}
        contentContainerStyle={{ paddingBottom: 24 }}
      />
    </View>
  );
}

function TagPickerModal({
  visible,
  initialSelected,
  onApply,
  onClose,
}: {
  visible: boolean;
  initialSelected: string[];
  onApply: (selected: string[]) => void;
  onClose: () => void;
}) {
  const client = useClient();
  const [selected, setSelected] = useState<string[]>(initialSelected);
  const [q, setQ] = useState('');

  React.useEffect(() => {
    if (visible) setSelected(initialSelected);
  }, [visible, initialSelected]);

  const { data, isLoading } = useQuery({
    queryKey: ['tags-popular', q],
    queryFn: () =>
      client.listTags({
        q: q.trim() || undefined,
        order: 'popular',
        per_page: 200,
        only_with_content: true,
      }),
    enabled: visible,
  });
  const tags: TagOut[] = data?.items ?? [];

  const toggle = (slug: string) => {
    setSelected((prev) =>
      prev.includes(slug) ? prev.filter((s) => s !== slug) : [...prev, slug],
    );
  };

  return (
    <SheetModal visible={visible} onRequestClose={onClose}>
        <View style={modalStyles.sheet}>
          <View style={modalStyles.header}>
            <Text style={modalStyles.title}>Filter by tags</Text>
            <Pressable onPress={onClose}>
              <Text style={modalStyles.close}>✕</Text>
            </Pressable>
          </View>
          <TextInput
            style={modalStyles.search}
            placeholder="Search tags…"
            placeholderTextColor={theme.muted}
            value={q}
            onChangeText={setQ}
            autoCapitalize="none"
          />
          {isLoading ? (
            <ActivityIndicator color={theme.fg} style={{ marginTop: 16 }} />
          ) : (
            <ScrollView style={modalStyles.chipScroll} contentContainerStyle={modalStyles.chipRow}>
              {tags.map((t) => {
                const on = selected.includes(t.slug);
                return (
                  <Pressable
                    key={t.id}
                    onPress={() => toggle(t.slug)}
                    style={[modalStyles.chip, on && modalStyles.chipOn]}
                  >
                    <Text style={[modalStyles.chipText, on && modalStyles.chipTextOn]}>
                      {t.name}
                    </Text>
                  </Pressable>
                );
              })}
              {tags.length === 0 ? (
                <Text style={modalStyles.muted}>No results</Text>
              ) : null}
            </ScrollView>
          )}
          <View style={modalStyles.footer}>
            <Pressable
              style={modalStyles.footerBtn}
              onPress={() => setSelected([])}
              disabled={selected.length === 0}
            >
              <Text
                style={[modalStyles.footerBtnText, selected.length === 0 && { opacity: 0.4 }]}
              >
                Clear
              </Text>
            </Pressable>
            <Pressable
              style={[modalStyles.footerBtn, modalStyles.footerBtnPrimary]}
              onPress={() => onApply(selected)}
            >
              <Text style={modalStyles.footerBtnTextPrimary}>
                Apply{selected.length > 0 ? ` (${selected.length})` : ''}
              </Text>
            </Pressable>
          </View>
        </View>
    </SheetModal>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg, paddingHorizontal: 12, paddingTop: SCREEN_PAD_TOP },
  hiddenNote: { color: theme.muted, fontSize: 12, marginTop: -6, marginBottom: 8, paddingHorizontal: 4 },
  subtitle: { color: theme.muted, marginBottom: 8, paddingHorizontal: 4 },
  muted: { color: theme.muted, textAlign: 'center', marginTop: 24, fontSize: 14 },
  error: { color: theme.bad, padding: 12 },
});

const modalStyles = StyleSheet.create({
  sheet: {
    backgroundColor: theme.bg,
    borderTopLeftRadius: 16,
    borderTopRightRadius: 16,
    maxHeight: '80%',
    padding: 16,
  },
  header: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 },
  title: { color: theme.fg, fontSize: 17, fontWeight: '700' },
  close: { color: theme.muted, fontSize: 20, padding: 4 },
  search: {
    backgroundColor: theme.card,
    borderColor: theme.borderStrong,
    borderWidth: 1,
    borderRadius: 10,
    color: theme.fg,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
    marginBottom: 12,
  },
  chipScroll: { maxHeight: 380 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, paddingBottom: 8 },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 999,
    backgroundColor: theme.card,
    borderColor: theme.border,
    borderWidth: 1,
  },
  chipOn: { backgroundColor: theme.accentDeep, borderColor: theme.accentText },
  chipText: { color: theme.fg, fontSize: 13 },
  chipTextOn: { color: theme.fg, fontWeight: '700' },
  muted: { color: theme.muted, fontSize: 13, paddingVertical: 8 },
  footer: { flexDirection: 'row', gap: 8, marginTop: 12, justifyContent: 'flex-end' },
  footerBtn: { paddingHorizontal: 14, paddingVertical: 10, borderRadius: 10 },
  footerBtnText: { color: theme.muted, fontSize: 14, fontWeight: '600' },
  footerBtnPrimary: { backgroundColor: theme.accent },
  footerBtnTextPrimary: { color: theme.bg, fontSize: 14, fontWeight: '700' },
});
