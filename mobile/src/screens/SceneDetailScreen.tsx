import type { RouteProp } from '@react-navigation/native';
import { useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import React from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import { BlurBackdrop } from '../components/BlurBackdrop';
import { usePreferences } from '../PreferencesContext';
import { useClient } from '../ClientContext';
import { dropScenesFromLists } from '../SceneActionsContext';
import { usePlaybackStart } from '../lib/usePlaybackStart';
import { useSetWatchLater } from '../lib/watchLater';
import { durationLabel } from '../lib/formatDuration';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import { HeaderIconButton } from '../ui';
import type { PlaybackSource, SceneOut } from '../types';

export function SceneDetailScreen() {
  const client = useClient();
  const queryClient = useQueryClient();
  const route = useRoute<RouteProp<RootStackParamList, 'SceneDetail'>>();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'SceneDetail'>>();
  const { id, autoplay, bestQuality } = route.params;

  const { data, isLoading, error } = useQuery({
    queryKey: ['scene', id],
    queryFn: () => client.getScene(id),
  });
  // Warunek trzech auto-uzupelnien ponizej (tagi, dlugosc, miniatura) i przycisku Refresh.
  const hasTubeSource = !!data?.playback_sources.some((s) => s.origin?.startsWith('tube:'));

  const isFav = data?.is_favorite ?? false;
  const favMutation = useMutation({
    mutationFn: () => (isFav ? client.removeSceneFavorite(id) : client.addSceneFavorite(id)),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scene', id] });
      queryClient.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
    },
  });

  const isLater = data?.is_watch_later ?? false;
  const setWatchLater = useSetWatchLater();
  const [laterBusy, setLaterBusy] = React.useState(false);
  const toggleLater = React.useCallback(async () => {
    setLaterBusy(true);
    await setWatchLater('scene', id, !isLater, { toast: true });
    setLaterBusy(false);
  }, [setWatchLater, id, isLater]);

  // Auto-enrich tags z tube'a gdy scena ma 0 tagów + jest tube playback source.
  // Mainstream tubes (xhamster/porntrex/eporner/...) mają categories per scene które
  // yt-dlp generic nie wyciąga. Strzelamy raz przy otwarciu sceny, endpoint jest
  // idempotentny, kolejne otwarcia tej samej sceny już nic nie robią (gdy są tagi).
  const enrichMutation = useMutation({
    mutationFn: () => client.enrichSceneTags(id),
    onSuccess: (out) => {
      if (out.added > 0) {
        queryClient.invalidateQueries({ queryKey: ['scene', id] });
      }
    },
  });
  React.useEffect(() => {
    if (!data) return;
    if (data.tags.length > 0) return;
    if (!hasTubeSource) return;
    if (enrichMutation.isPending || enrichMutation.isSuccess) return;
    enrichMutation.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.id, data?.tags.length]);

  // Auto-enrich duration: youporn/xvideos/xnxx/etc udostępniają og:video:duration
  // lub LD-JSON ISO 8601, direct scrapery (search-only) ich nie pobierają, więc
  // sceny przychodzą z duration_sec=null. Tu jeden fetch → backfill. Bez tego
  // dedup capuje composite na 0.85 (bez strong signal), co ratuje od false-merge,
  // ale też blokuje legit auto-merges między tymi samymi scenami z różnych tube'ów.
  const enrichDurationMutation = useMutation({
    mutationFn: () => client.enrichSceneDuration(id),
    onSuccess: (out) => {
      if (out.duration_sec) {
        queryClient.invalidateQueries({ queryKey: ['scene', id] });
      }
    },
  });
  React.useEffect(() => {
    if (!data) return;
    if (data.duration_sec) return;
    if (!hasTubeSource) return;
    if (enrichDurationMutation.isPending || enrichDurationMutation.isSuccess) return;
    enrichDurationMutation.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.id, data?.duration_sec]);

  // Auto-enrich thumbnail: dla scen ingestowanych z search-only scrapery
  // (hdporn92, sxyland, sxyprn itp.) thumbnail_url=None w PlaybackSource.
  // Detail page wystawia og:image, jeden fetch tu napełnia wszystkie źródła
  // dla tej sceny. SceneDetail = naturalny moment (user już patrzy na hero).
  const enrichThumbMutation = useMutation({
    mutationFn: () => client.enrichSceneThumbnail(id),
    onSuccess: (out) => {
      if (out.thumbnail_url) {
        queryClient.invalidateQueries({ queryKey: ['scene', id] });
        queryClient.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
      }
    },
  });
  React.useEffect(() => {
    if (!data) return;
    const hasThumb = data.playback_sources.some((s) => s.thumbnail_url);
    if (hasThumb) return;
    if (!hasTubeSource) return;
    if (enrichThumbMutation.isPending || enrichThumbMutation.isSuccess) return;
    enrichThumbMutation.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.id]);

  // Ręczny refresh miniatury (force), zgłoszenie d3376a71: zepsuta/stała miniaturka
  // (np. rotting sxyprn/trafficdeposit). Nadpisuje istniejącą świeżą ze strony tube'a.
  const refreshThumbMutation = useMutation({
    mutationFn: () => client.enrichSceneThumbnail(id, true),
    onSuccess: (out) => {
      queryClient.invalidateQueries({ queryKey: ['scene', id] });
      queryClient.invalidateQueries({ queryKey: ['scenes'], refetchType: 'none' });
      Alert.alert(
        'Thumbnail',
        out.thumbnail_url ? 'Refreshed from the source page.' : 'Could not fetch a fresh thumbnail.',
      );
    },
    onError: (e) => Alert.alert('Thumbnail', e instanceof Error ? e.message : String(e)),
  });

  // Stan ładowania hero-miniatury: 'ok' (załadowała się, domyślnie, brak migotania
  // przycisku), 'none' (brak URL), 'broken' (onError). Steruje widocznością przycisku
  // Refresh. Reset przy zmianie sceny.
  const [thumbState, setThumbState] = React.useState<'none' | 'ok' | 'broken'>('ok');
  React.useEffect(() => {
    setThumbState('ok');
  }, [id]);

  // Long-press tag → confirm → DELETE relację scene_tag (tag zostaje w słowniku,
  // ale scena go nie ma). User-curated odśmiecanie błędnych tagów.
  const removeTagMutation = useMutation({
    mutationFn: (tagId: string) => client.removeTagFromScene(id, tagId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['scene', id] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });
  // Long-press performer pill → DELETE relację scene_performer. Analogicznie
  // do tagów: false-match fuzzy (np. "anna bella" trafiona pod "Bad Bella" przez
  // alias "Bella") usuwany ręcznie z konkretnej sceny, performerka zostaje w
  // słowniku, tylko ta scena ją odpina (zgłoszenia #03e8044a, #12b8c122).
  const removePerformerMutation = useMutation({
    mutationFn: (perfId: string) => client.removePerformerFromScene(id, perfId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['scene', id] }),
    onError: (e) => Alert.alert('Failed', e instanceof Error ? e.message : String(e)),
  });
  const onPerformerLongPress = (perfId: string, perfName: string) => {
    Alert.alert(
      'Remove performer',
      `Remove "${perfName}" from this scene?`,
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Remove',
          style: 'destructive',
          onPress: () => removePerformerMutation.mutate(perfId),
        },
      ],
    );
  };

  const onTagLongPress = (tagId: string, tagName: string) => {
    Alert.alert(
      'Remove tag',
      `Remove tag "${tagName}" from this scene?`,
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Remove',
          style: 'destructive',
          onPress: () => removeTagMutation.mutate(tagId),
        },
      ],
    );
  };

  React.useLayoutEffect(() => {
    nav.setOptions({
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
  }, [nav, isFav, favMutation, isLater, toggleLater, laterBusy, data]);

  if (isLoading) return <ActivityIndicator style={{ flex: 1, backgroundColor: theme.bg }} color={theme.fg} />;
  if (error instanceof Error) return <Text style={styles.error}>{error.message}</Text>;
  if (!data) return null;

  // Nazwa serwisu z originu ('tube:sxyprncom' → 'sxyprn'). To zastępuje sekcję SOURCES,
  // która pokazywała wewnętrzną nazwę konektora ("TUBE-SCRAPER") i nic użytkownikowi
  // nie mówiła (decyzja 2026-08-18).
  const sourceLabel = (() => {
    const origin = data.playback_sources.find((x) => x.origin)?.origin;
    if (!origin) return null;
    const raw = origin.replace(/^tube:/, '').trim();
    return raw ? raw.replace(/(com|net|org|xxx|tv|to)$/i, '') || raw : null;
  })();

  const backdropUrl =
    data.playback_sources.find((s) => s.thumbnail_url)?.thumbnail_url ??
    data.playback_sources.find((s) => s.animated_thumbnail_url)?.animated_thumbnail_url;

  return (
    <ScrollView style={styles.container} contentContainerStyle={styles.scrollContent}>
      {backdropUrl ? <Backdrop url={backdropUrl} /> : null}
      <Hero data={data} onThumbState={setThumbState} />

      <View style={styles.body}>
        {/* Refresh pokazujemy gdy wyświetlana miniatura faktycznie się NIE ładuje
            (brak URL lub obraz padł, onError), nie tylko po obecności URL. Łączy
            feedback 26c114ed (nie na każdej scenie z dobrą miniaturą) i ef0c6a5a
            (thumbnail_url bywa obecny, ale obraz 404 → user widzi puste pole). */}
        {hasTubeSource && thumbState !== 'ok' ? (
          <Pressable
            style={styles.refreshThumbBtn}
            onPress={() => refreshThumbMutation.mutate()}
            disabled={refreshThumbMutation.isPending}
          >
            <Text style={styles.refreshThumbText}>
              {refreshThumbMutation.isPending ? 'Refreshing thumbnail…' : '↻ Refresh thumbnail'}
            </Text>
          </Pressable>
        ) : null}

        {/* Studio · serwis · długość w jednej linii, zamiast osobnej sekcji STUDIO na
            jeden chip. Studio ZOSTAJE klikalne, bo to wejście do jego scen (zwinięcie
            wyglądu nie może zabrać funkcji). */}
        <View style={styles.factRow}>
          {data.studio ? (
            <Pressable
              onPress={() =>
                nav.push('StudioScenes', {
                  id: data.studio!.slug,
                  studioId: data.studio!.id,
                  name: data.studio!.name,
                  vertical: data.vertical,
                })
              }
            >
              <Text style={styles.factLink} numberOfLines={1}>
                {data.studio.name}
                {data.studio.network ? ` · ${data.studio.network}` : ''}
              </Text>
            </Pressable>
          ) : null}
          {sourceLabel ? <Text style={styles.factDim}>{sourceLabel}</Text> : null}
        </View>

        {(data.code || data.director) && (
          <View style={styles.metaRow}>
            {data.code ? <Text style={styles.metaDim}>code · {data.code}</Text> : null}
            {data.director ? <Text style={styles.metaDim}>dir · {data.director}</Text> : null}
          </View>
        )}

        {data.performers.length > 0 && (
          <Section title="Performers">
            <View style={styles.pillRow}>
              {data.performers.map((p) => (
                <Pressable
                  key={p.id}
                  style={styles.pillPrimary}
                  onPress={() =>
                    nav.push('PerformerScenes', { id: p.id, name: p.canonical_name, vertical: data.vertical })
                  }
                  onLongPress={() => onPerformerLongPress(p.id, p.canonical_name)}
                  delayLongPress={400}
                >
                  <Text style={styles.pillPrimaryText}>
                    {p.canonical_name}
                    {p.as_alias ? ` (as ${p.as_alias})` : ''}
                  </Text>
                </Pressable>
              ))}
            </View>
            <Text style={styles.tagHint}>long-press to remove from this scene</Text>
          </Section>
        )}

        {data.tags.length > 0 && (
          <Section title="Tags">
            <View style={styles.pillRow}>
              {data.tags.map((t) => (
                <Pressable
                  key={t.id}
                  style={styles.pillSecondary}
                  onPress={() => nav.push('TagScenes', { slug: t.slug, name: t.name, vertical: data.vertical })}
                  onLongPress={() => onTagLongPress(t.id, t.name)}
                  delayLongPress={500}
                >
                  <Text style={styles.pillSecondaryText}>{t.name}</Text>
                </Pressable>
              ))}
            </View>
            <Text style={styles.tagHint}>long-press to remove from this scene</Text>
          </Section>
        )}

        {data.playback_sources.length > 0 && (
          <Section title="Watch">
            {data.playback_sources.map((p, i) => (
              <PlaybackButton
                key={p.id}
                sceneId={data.id}
                sceneDurationSec={data.duration_sec ?? null}
                source={p}
                // Quick-play: pierwsze źródło (backend-ranked native-first) odpala się samo.
                // onAutoPlayConsumed czyści param autoplay, żeby reorder listy (np. po
                // "Mark broken" usuwa martwe źródło) nie odpalał kolejnego źródła sam
                // z siebie, bo nowy i===0 dostałby autoPlay=true (review 2/6).
                autoPlay={!!autoplay && i === 0}
                // Nastepny film z odtwarzacza: bez pytania o jakosc.
                preferBest={!!autoplay && !!bestQuality && i === 0}
                onAutoPlayConsumed={() => nav.setParams({ autoplay: false })}
              />
            ))}
            <Text style={styles.tagHint}>long-press: open in browser / mark as broken</Text>
          </Section>
        )}

        {data.description ? (
          <Section title="Description">
            <Text style={styles.description}>{data.description}</Text>
          </Section>
        ) : null}

        <SimilarRail sceneId={data.id} />
      </View>
    </ScrollView>
  );
}

// Rail "podobne sceny", ranking backendu po wspólnych performerach/tagach
// (GET /scenes/{id}/similar). Lazy: dociąga się po wyrenderowaniu detalu, znika
// gdy brak dopasowań. Tap → push nowego SceneDetail (stackuje się, back wraca).
function SimilarRail({ sceneId }: { sceneId: string }) {
  const client = useClient();
  const queryClient = useQueryClient();
  const nav = useNavigation<NativeStackNavigationProp<RootStackParamList, 'SceneDetail'>>();
  const { data } = useQuery({
    queryKey: ['similar', sceneId],
    queryFn: () => client.getSimilarScenes(sceneId, 12),
    staleTime: 5 * 60_000,
  });
  // Przytrzymanie podobnej sceny = "to ta sama scena": wlewamy ja w biezaca (ta zostaje).
  // Zgloszenie 32d6371f: podobne sceny to czesto ten sam film z innego serwisu.
  const mergeIntoThis = (sc: SceneOut) => {
    Alert.alert(
      'Same scene as this one?',
      `"${sc.title}" will be merged into the scene you are viewing. Its links, cast and tags move here and it disappears from lists.`,
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Merge into this scene',
          style: 'destructive',
          onPress: async () => {
            try {
              await client.mergeDuplicateScene(sceneId, sc.id);
              queryClient.invalidateQueries({ queryKey: ['scene', sceneId] });
              queryClient.invalidateQueries({ queryKey: ['similar', sceneId] });
              // Bez pobierania list od nowa (zgloszenie 9a5d2416), patrz dropScenesFromLists.
              dropScenesFromLists(queryClient, [sc.id]);
            } catch (e) {
              Alert.alert('Merge failed', e instanceof Error ? e.message : String(e));
            }
          },
        },
      ],
    );
  };
  const items = data?.items ?? [];
  if (items.length === 0) return null;
  return (
    <Section title="Similar scenes">
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.simRailContent}
      >
        {items.map((sc) => {
          const thumb = sc.playback_sources.find((s) => s.thumbnail_url)?.thumbnail_url;
          const mins = sc.duration_sec ? Math.floor(sc.duration_sec / 60) : null;
          return (
            <Pressable
              key={sc.id}
              style={styles.simCard}
              onPress={() => nav.push('SceneDetail', { id: sc.id })}
              onLongPress={() => mergeIntoThis(sc)}
              delayLongPress={450}
            >
              <View style={styles.simThumbWrap}>
                <Image
                  source={thumb ? { uri: thumb } : undefined}
                  style={StyleSheet.absoluteFill}
                  contentFit="cover"
                  transition={150}
                />
                {mins !== null ? (
                  <View style={styles.simDurBadge}>
                    <Text style={styles.simDurText}>{mins}m</Text>
                  </View>
                ) : null}
              </View>
              <Text style={styles.simTitle} numberOfLines={2}>
                {sc.title}
              </Text>
            </Pressable>
          );
        })}
      </ScrollView>
      <Text style={styles.tagHint}>long-press a scene that is the same as this one to merge it here</Text>
    </Section>
  );
}

/** Margines miniatury od brzegow: rozmyte tlo ma ja obramowac, nie tylko lezec pod trescia. */
const HERO_INSET = 12;
const HERO_TOP = 10; // == styles.hero.marginTop

/**
 * Rozmyta miniatura pod gorna czescia ekranu (components/BlurBackdrop), az do zrodel.
 * Statyczna miniatura przed animowana: rozmywanie GIF-a co klatke to strata baterii, a po
 * rozmyciu i tak nie widac ruchu.
 */
function Backdrop({ url }: { url: string }) {
  const { width } = useWindowDimensions();
  const heroBottom = HERO_TOP + Math.round((width - HERO_INSET * 2) * (9 / 16));
  // Wyrazne tylko obramowanie miniatury; napisy pod nia (studio, osoby, tagi) na prawie
  // zwyklym tle, bo czerwien akcentu na jasnym rozmyciu nie miala kontrastu (ed1eea00).
  return <BlurBackdrop url={url} height={heroBottom + 520} clearTop={heroBottom} />;
}

function Hero({
  data,
  onThumbState,
}: {
  data: SceneOut;
  onThumbState?: (s: 'none' | 'ok' | 'broken') => void;
}) {
  const { width } = useWindowDimensions();
  const heroHeight = Math.round((width - HERO_INSET * 2) * (9 / 16));

  const animatedUrl = data.playback_sources.find((s) => s.animated_thumbnail_url)
    ?.animated_thumbnail_url;
  const staticUrl = data.playback_sources.find((s) => s.thumbnail_url)?.thumbnail_url;
  // Statyczna pierwsza, jak kafelek i tlo: animated_thumbnail_url to zawsze mp4/webm (145 tys.
  // w bazie), ktorego expo-image nie wyswietli, a /proxy/img sciagal przy tym caly plik.
  const url = staticUrl ?? animatedUrl;

  React.useEffect(() => {
    if (!url) onThumbState?.('none');
  }, [url, onThumbState]);

  // Data zostaje na hero; studio/serwis/długość przeniesione do klikalnej linii w body
  // (makieta 2026-08-18), bo studio MUSI dalej prowadzić do swoich scen.
  const meta = data.release_date ?? '';
  const durLabel = durationLabel(data.duration_sec);
  const qLabel =
    data.max_quality_p && data.max_quality_p >= 720
      ? data.max_quality_p >= 2160
        ? '4K'
        : `${data.max_quality_p}p`
      : null;

  if (!url) {
    return (
      <View style={[styles.heroFallback, { minHeight: heroHeight * 0.55 }]}>
        <Text style={styles.heroTitle} numberOfLines={3}>
          {data.title}
        </Text>
        {meta ? <Text style={styles.heroMeta}>{meta}</Text> : null}
      </View>
    );
  }

  return (
    <View style={[styles.hero, { height: heroHeight }]}>
      <Image
        source={{ uri: url }}
        style={StyleSheet.absoluteFill}
        contentFit="cover"
        transition={200}
        onLoad={() => onThumbState?.('ok')}
        onError={() => onThumbState?.('broken')}
      />
      {/* Miniatura w ramce na rozmytym tle: dol ciemnieje pod tytul, ale nie w kolor tla
          strony, bo pod spodem jest juz tlo z tej samej miniatury. */}
      <LinearGradient
        colors={['transparent', 'rgba(0,0,0,0.35)', 'rgba(0,0,0,0.85)']}
        locations={[0, 0.5, 1]}
        style={StyleSheet.absoluteFill}
        pointerEvents="none"
      />
      {/* Rogi jak na kafelku: jakość po lewej, długość po prawej. Ten sam język,
          więc przejście z siatki do szczegółów nie zmienia zasad czytania. */}
      {qLabel ? (
        <View style={styles.heroBadgeLeft}>
          <Text style={styles.heroBadgeText}>{qLabel}</Text>
        </View>
      ) : null}
      {durLabel ? (
        <View style={styles.heroBadgeRight}>
          <Text style={styles.heroBadgeText}>{durLabel}</Text>
        </View>
      ) : null}
      <View style={styles.heroOverlay}>
        <Text style={styles.heroTitle} numberOfLines={3}>
          {data.title}
        </Text>
        {meta ? <Text style={styles.heroMeta}>{meta}</Text> : null}
      </View>
    </View>
  );
}

/** Nagłówek + cienka kreska ciągnąca się do prawej krawędzi. Daje ekranowi rytm,
 *  którego brakowało, gdy cztery sekcje miały cztery różne odstępy (makieta 2026-08-18). */
function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <View style={styles.section}>
      <View style={styles.sectionHead}>
        <Text style={styles.sectionTitle}>{title}</Text>
        <View style={styles.sectionRule} />
      </View>
      {children}
    </View>
  );
}

function PlaybackButton({
  sceneId,
  sceneDurationSec,
  source,
  autoPlay = false,
  preferBest = false,
  onAutoPlayConsumed,
}: {
  sceneId: string;
  sceneDurationSec: number | null;
  source: PlaybackSource;
  autoPlay?: boolean;
  preferBest?: boolean;
  onAutoPlayConsumed?: () => void;
}) {
  const client = useClient();
  const queryClient = useQueryClient();

  // Każde uruchomienie oznaczamy jako "zaczęte" (position_sec=0 przy pierwszym razie):
  // stąd rail Continue watching i `last_played_at` na home.
  const markStarted = React.useCallback(() => {
    client
      .upsertProgress(sceneId, { position_sec: 0, duration_sec: sceneDurationSec ?? undefined })
      .then(() => queryClient.invalidateQueries({ queryKey: ['watch-recent'] }))
      .catch(() => {
        // best-effort, nie blokujemy odtwarzania
      });
  }, [client, sceneId, sceneDurationSec, queryClient]);

  // "Tap to play": autostart podmienia ekran sceny na odtwarzacz (wstecz wraca na liste).
  // Reczne stukniecie zrodla na tym ekranie zostawia szczegoly pod odtwarzaczem jak dotad.
  const { tapToPlay } = usePreferences();
  const replaceRef = React.useRef(false);
  const playback = usePlaybackStart({
    kind: 'scene',
    entityId: sceneId,
    title: source.origin,
    durationSec: sceneDurationSec,
    source,
    onStarted: markStarted,
    preferBest,
    replaceScreen: replaceRef,
  });

  // Quick-play z kafelka (▶ → SceneDetail autoplay): odpal to źródło raz na mount.
  const didAutoPlayRef = React.useRef(false);
  React.useEffect(() => {
    if (autoPlay && !didAutoPlayRef.current) {
      didAutoPlayRef.current = true;
      onAutoPlayConsumed?.(); // wyczyść param, zanim reorder listy odpali kolejne źródło
      replaceRef.current = tapToPlay;
      void playback.start();
    }
    // start celowo poza deps: strzał raz na mount, nie przy każdym re-renderze.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPlay]);

  // origin 'tube:hqpornercom' → 'hqpornercom'
  const label = source.origin.includes(':') ? source.origin.split(':').slice(1).join(':') : source.origin;
  const isTube = source.origin.startsWith('tube:') || source.origin.startsWith('pornapp:');
  const action = isTube ? (playback.resolving ? 'resolving…' : 'pick quality & play') : 'open in browser';

  return (
    <>
      <Pressable
        style={({ pressed }) => [
          styles.watchButton,
          pressed && styles.watchButtonPressed,
        ]}
        onPress={() => {
          replaceRef.current = false;
          void playback.start();
        }}
        onLongPress={playback.onLongPress}
        delayLongPress={500}
        disabled={playback.resolving}
      >
        <Text style={styles.watchLabel}>{label}</Text>
        <Text style={styles.watchMeta}>
          {source.quality ? `${source.quality} · ` : ''}
          {source.duration_sec ? `${Math.floor(source.duration_sec / 60)}m · ` : ''}
          {action}
        </Text>
      </Pressable>
      {playback.modals}
    </>
  );
}

const styles = StyleSheet.create({
  headerIcons: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  container: { flex: 1, backgroundColor: theme.bg },
  scrollContent: { paddingBottom: 32 },

  hero: {
    marginHorizontal: HERO_INSET,
    marginTop: HERO_TOP,
    borderRadius: 14,
    backgroundColor: theme.card,
    overflow: 'hidden',
  },
  // Znaczki u gory: na dole stoi tytul z data i jakosc wchodzila na date (2026-11-09).
  heroBadgeLeft: {
    position: 'absolute',
    left: 12,
    top: 12,
    backgroundColor: 'rgba(0,0,0,0.78)',
    paddingHorizontal: 7,
    paddingVertical: 3,
    borderRadius: 5,
  },
  heroBadgeRight: {
    position: 'absolute',
    right: 12,
    top: 12,
    backgroundColor: 'rgba(0,0,0,0.78)',
    paddingHorizontal: 7,
    paddingVertical: 3,
    borderRadius: 5,
  },
  heroBadgeText: { color: theme.fg, fontSize: 11, fontFamily: fonts.mono, letterSpacing: 0.3 },
  factRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginTop: 10 },
  factLink: { color: theme.accentText, fontSize: 13, fontFamily: fonts.medium },
  factDim: {
    color: theme.muted,
    fontSize: 11,
    fontFamily: fonts.mono,
    textTransform: 'uppercase',
    letterSpacing: 0.5,
  },
  heroOverlay: {
    position: 'absolute',
    left: 16,
    right: 16,
    bottom: 12,
  },
  heroFallback: {
    paddingHorizontal: 16,
    paddingTop: 24,
    paddingBottom: 16,
    backgroundColor: theme.bgElevated,
    justifyContent: 'flex-end',
  },
  heroTitle: {
    color: theme.fg,
    fontSize: 24,
    fontWeight: '800',
    letterSpacing: -0.3,
    textShadowColor: 'rgba(0,0,0,0.6)',
    textShadowOffset: { width: 0, height: 1 },
    textShadowRadius: 4,
  },
  heroMeta: {
    color: theme.muted,
    fontSize: 13,
    marginTop: 6,
    fontWeight: '500',
  },

  body: { paddingHorizontal: 16, paddingTop: 8 },
  metaRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 14, marginTop: 8 },
  metaDim: { color: theme.mutedDim, fontSize: 12, fontWeight: '500' },

  section: { marginTop: 22 },
  sectionHead: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 10 },
  sectionRule: { flex: 1, height: 1, backgroundColor: theme.border },
  // muted zamiast mutedDim: na rozmytym tle (Backdrop) ciemniejszy szary ginal.
  sectionTitle: {
    color: theme.muted,
    fontSize: 11,
    textTransform: 'uppercase',
    letterSpacing: 1.2,
    fontWeight: '700',
  },

  pillRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },

  // Tlo prawie kryjace: na rozmytej jasnej miniaturze czerwony napis na 10% akcentu ginal
  // (zgloszenie a6bc7e09, 2026-11-09: "kiepsko widac aktorow"). Na zwyklym tle bez zmiany.
  pillPrimary: {
    borderColor: theme.accentText,
    borderWidth: 1,
    backgroundColor: 'rgba(21,17,13,0.78)',
    borderRadius: 16,
    paddingHorizontal: 12,
    paddingVertical: 6,
  },
  pillPrimaryText: {
    color: theme.accentGlow,
    fontSize: 13,
    fontWeight: '600',
  },

  pillSecondary: {
    borderColor: theme.border,
    borderWidth: 1,
    backgroundColor: 'rgba(21,17,13,0.6)',
    borderRadius: 14,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  pillSecondaryText: {
    color: theme.muted,
    fontSize: 13,
  },
  tagHint: { color: theme.mutedDim, fontSize: 11, marginTop: 6 },
  simRailContent: { gap: 12, paddingRight: 8, paddingTop: 4 },
  simCard: { width: 160 },
  simThumbWrap: {
    width: 160,
    height: 90,
    borderRadius: 8,
    overflow: 'hidden',
    backgroundColor: 'rgba(255,255,255,0.06)',
  },
  simDurBadge: {
    position: 'absolute',
    right: 5,
    bottom: 5,
    backgroundColor: 'rgba(0,0,0,0.7)',
    borderRadius: 4,
    paddingHorizontal: 5,
    paddingVertical: 1,
  },
  simDurText: { color: '#fff', fontSize: 11, fontWeight: '600' },
  simTitle: { color: theme.fg, fontSize: 12, marginTop: 6, lineHeight: 16 },
  refreshThumbBtn: {
    alignSelf: 'flex-start',
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: theme.border,
    backgroundColor: theme.card,
    marginBottom: 12,
  },
  refreshThumbText: { color: theme.muted, fontSize: 13, fontWeight: '600' },

  description: { color: theme.fg, fontSize: 14, lineHeight: 21 },
  error: { color: theme.bad, padding: 16 },

  watchButton: {
    backgroundColor: theme.bgElevated,
    borderColor: theme.accentText,
    borderWidth: 1.5,
    borderRadius: 12,
    padding: 14,
    marginBottom: 10,
    shadowColor: theme.accent,
    shadowOffset: { width: 0, height: 0 },
    shadowOpacity: 0.25,
    shadowRadius: 8,
    elevation: 3,
  },
  watchButtonPressed: {
    backgroundColor: `${theme.accent}26`,
    borderColor: theme.accentGlow,
  },
  watchLabel: { color: theme.accentGlow, fontWeight: '700', fontSize: 15 },
  watchMeta: { color: theme.muted, fontSize: 12, marginTop: 4 },
});
