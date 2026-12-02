// Szczegoly komiksu (26.11.2026): okladka, artysci, gatunki, parodie, postaci, rozdzialy,
// "Read" albo "Continue" do czytnika i gwiazdka ulubionych.
import { RouteProp, useFocusEffect, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Image } from 'expo-image';
import React from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useClient } from '../ClientContext';
import { BlurBackdrop } from '../components/BlurBackdrop';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import type { ComicName } from '../types';
import { HeaderIconButton } from '../ui';
import { shortChapterTitle } from '../lib/comicTitles';

type Nav = NativeStackNavigationProp<RootStackParamList, 'ComicDetail'>;

function compactViews(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}K`;
  return String(n);
}

export function ComicDetailScreen() {
  const client = useClient();
  const queryClient = useQueryClient();
  const route = useRoute<RouteProp<RootStackParamList, 'ComicDetail'>>();
  const navigation = useNavigation<Nav>();
  const { id } = route.params;

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['comic', id],
    queryFn: () => client.getComic(id),
  });
  // Po powrocie z czytnika przycisk ma pokazac nowe miejsce (Continue ch X).
  useFocusEffect(
    React.useCallback(() => {
      refetch();
    }, [refetch]),
  );

  const isFav = data?.is_favorite ?? false;
  const favMutation = useMutation({
    mutationFn: async () => {
      if (isFav) await client.removeFavoriteComic(id);
      else await client.addFavoriteComic(id);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['comic', id] });
      queryClient.invalidateQueries({ queryKey: ['favorites-comics'] });
    },
  });

  React.useLayoutEffect(() => {
    navigation.setOptions({
      title: data?.title ?? 'Comic',
      headerRight: () => (
        <HeaderIconButton
          icon={isFav ? 'star' : 'star-outline'}
          active={isFav}
          accessibilityLabel={isFav ? 'Remove from favorites' : 'Add to favorites'}
          onPress={() => favMutation.mutate()}
          disabled={favMutation.isPending}
        />
      ),
    });
  }, [navigation, data?.title, isFav, favMutation]);

  if (isLoading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.fg} />
      </View>
    );
  }
  if (error || !data) {
    return (
      <View style={styles.center}>
        <Text style={styles.errorText}>{error instanceof Error ? error.message : 'Comic not found'}</Text>
      </View>
    );
  }

  const progress = data.progress;
  const resumeChapter =
    progress?.chapter_id && !progress.finished ? data.chapters.find((c) => c.id === progress.chapter_id) : undefined;
  const first = data.chapters[0];
  const read = (chapterId: string, page = 0) =>
    navigation.navigate('ComicReader', { comicId: data.id, chapterId, page });
  const openTag = (t: ComicName) => navigation.navigate('ComicList', { tag: t.slug, name: t.name });

  const meta = [
    data.kind,
    data.status,
    `${data.chapter_count} ${data.chapter_count === 1 ? 'chapter' : 'chapters'}`,
    data.views > 0 ? `${compactViews(data.views)} views` : null,
  ].filter(Boolean);

  return (
    <ScrollView style={styles.container} contentContainerStyle={{ paddingBottom: 32 }}>
      {data.cover_url ? <BlurBackdrop url={data.cover_url} height={520} /> : null}
      <View style={styles.heroRow}>
        {data.cover_url ? (
          <Image source={{ uri: data.cover_full_url ?? data.cover_url }} placeholder={{ uri: data.cover_url }}
            style={styles.cover} contentFit="cover" />
        ) : (
          <View style={styles.cover} />
        )}
        <View style={styles.heroMeta}>
          <Text style={styles.title}>{data.title}</Text>
          {data.artists.length > 0 ? (
            <Text style={styles.subtitle}>
              by{' '}
              {data.artists.map((a, i) => (
                <Text key={a.slug}>
                  {i > 0 ? ', ' : ''}
                  <Text
                    style={styles.link}
                    onPress={() => navigation.navigate('ComicList', { artist: a.slug, name: a.name })}
                  >
                    {a.name}
                  </Text>
                </Text>
              ))}
            </Text>
          ) : null}
          <Text style={styles.subtitle}>{meta.join(' · ')}</Text>
          {first ? (
            <Pressable
              style={styles.readBtn}
              onPress={() => (resumeChapter ? read(resumeChapter.id, progress?.page_index ?? 0) : read(first.id))}
            >
              <Text style={styles.readBtnText}>
                {resumeChapter
                  ? `Continue · ch ${resumeChapter.position + 1}, p ${(progress?.page_index ?? 0) + 1}`
                  : progress?.finished
                    ? 'Read again'
                    : 'Read'}
              </Text>
            </Pressable>
          ) : null}
        </View>
      </View>

      {data.description ? (
        <View style={styles.section}>
          <Text style={styles.body}>{data.description}</Text>
        </View>
      ) : null}

      <ChipSection title="Parodies" items={data.parodies} onPress={openTag} />
      <ChipSection title="Characters" items={data.characters} onPress={openTag} />
      <ChipSection title="Genres" items={[...data.genres, ...data.tags]} onPress={openTag} />

      {data.chapters.length > 0 ? (
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Chapters ({data.chapters.length})</Text>
          {data.chapters.map((c) => {
            const current = resumeChapter?.id === c.id;
            return (
              <Pressable key={c.id} style={styles.chapterRow} onPress={() => read(c.id)}>
                <Text style={[styles.chapterIndex, current && styles.current]}>{c.position + 1}</Text>
                <Text style={[styles.chapterTitle, current && styles.current]} numberOfLines={1}>
                  {shortChapterTitle(c.title, data.title, c.position)}
                </Text>
                {c.page_count ? <Text style={styles.chapterMeta}>{c.page_count} p</Text> : null}
              </Pressable>
            );
          })}
        </View>
      ) : null}

      {data.sources.length > 0 ? (
        <Text style={styles.sources}>from {data.sources.map((s) => s.origin).join(', ')}</Text>
      ) : null}
    </ScrollView>
  );
}

function ChipSection({
  title,
  items,
  onPress,
}: {
  title: string;
  items: ComicName[];
  onPress: (t: ComicName) => void;
}) {
  if (!items.length) return null;
  return (
    <View style={styles.section}>
      <Text style={styles.sectionTitle}>{title}</Text>
      <View style={styles.chipRow}>
        {items.map((t) => (
          <Pressable key={t.slug} style={styles.chip} onPress={() => onPress(t)}>
            <Text style={styles.chipText}>{t.name}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: theme.bg },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: theme.bg },
  errorText: { color: theme.bad },
  heroRow: { flexDirection: 'row', padding: 12, gap: 12 },
  cover: {
    width: 124,
    aspectRatio: 0.7,
    borderRadius: 8,
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: 'rgba(255,255,255,0.12)',
  },
  heroMeta: { flex: 1, gap: 4 },
  title: { color: theme.fg, fontSize: 18, fontWeight: '700' },
  subtitle: { color: theme.muted, fontSize: 13 },
  link: { color: theme.accentText, fontWeight: '600' },
  readBtn: {
    marginTop: 10,
    alignSelf: 'flex-start',
    backgroundColor: theme.accent,
    borderRadius: 16,
    paddingHorizontal: 16,
    paddingVertical: 8,
  },
  readBtnText: { color: theme.fg, fontSize: 13, fontWeight: '700' },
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
  chipText: { color: theme.fg, fontSize: 12 },
  chapterRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 8, gap: 8 },
  chapterIndex: { color: theme.muted, fontSize: 13, width: 28, fontFamily: fonts.mono },
  chapterTitle: { color: theme.fg, fontSize: 14, flex: 1 },
  chapterMeta: { color: theme.muted, fontSize: 12 },
  current: { color: theme.accentText, fontWeight: '700' },
  sources: { color: theme.mutedDim, fontSize: 11, paddingHorizontal: 14, marginTop: 6 },
});
