/**
 * Strona tworcy klipow: siatka jego klipow, tapniecie otwiera je na pelnym ekranie
 * i dalej przewija sie w pionie, tak jak w Edge.
 *
 * Skad sie wziela: zgloszenie z apki 2026-09-15 („cannot tap username as it's hidden
 * behind icon tray"). Pasek zaslanial podpis, ale pod nazwa tworcy i tak nic nie bylo.
 *
 * Dane: `GET /clips?creator=<nazwa>` (najnowsze pierwsze, strony po 60). Odtwarzanie
 * i dwa playery to ten sam `ClipPager` co w Edge.
 *
 * Telemetria: wysylamy TYLKO like/unlike i „nie interesuje". Ogladania stad NIE licza sie
 * do feedu: user wszedl na konkretnego tworce, wiec potraktowanie tego jak zwyklego
 * ogladania zabetonowaloby feed na nim.
 */
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useInfiniteQuery } from '@tanstack/react-query';
import { Image } from 'expo-image';
import React from 'react';
import { ActivityIndicator, BackHandler, FlatList, Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useClient } from '../ClientContext';
import { ClipPager, clipGone, clipSource } from '../components/swipe/ClipPager';
import { useClipLikes } from '../components/swipe/useClipLikes';
import { ClipsUnreachableNote, clipUnreachable } from '../components/swipe/ClipsUnreachable';
import { useSwipePrefs } from '../lib/swipePrefs';
import { newSessionId } from '../lib/swipeTelemetry';
import { clock } from '../lib/formatDuration';
import type { RootStackParamList } from '../navigation';
import { fonts, theme } from '../theme';
import type { ClipFeedItem, ClipOut } from '../types';

const PAGE = 60;
const COLS = 3;

function asFeedItem(clip: ClipOut): ClipFeedItem {
  return { clip, slot: 'creator', is_fresh: false };
}

export function ClipCreatorScreen() {
  const client = useClient();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList, 'ClipCreator'>>();
  const route = useRoute<RouteProp<RootStackParamList, 'ClipCreator'>>();
  const { creator } = route.params;

  const insets = useSafeAreaInsets();
  const [playing, setPlaying] = React.useState<number | null>(null);
  // Dzwiek jak w Edge, w obie strony: wczesniej profil zawsze startowal wyciszony.
  const [swipePrefs, setSwipePrefs] = useSwipePrefs();
  const soundOn = swipePrefs.soundOn;
  const likes = useClipLikes();
  const sessionId = React.useRef(newSessionId());
  const pagerRef = React.useRef<any>(null);
  // Miniatury ida wprost z RedGifs. Gdy zadna sie nie wczytala, a kilka padlo na bledzie
  // polaczenia, RedGifs jest z tej sieci nieosiagalny (zgloszenie b62f9a8c: pusta siatka).
  const thumbStats = React.useRef({ ok: 0, fail: 0 });
  const [thumbsBlocked, setThumbsBlocked] = React.useState(false);

  const q = useInfiniteQuery({
    queryKey: ['clips-by-creator', creator],
    queryFn: ({ pageParam }) => client.listClips({ creator, limit: PAGE, offset: pageParam as number }),
    initialPageParam: 0,
    getNextPageParam: (last, all) => (last.has_more ? all.length * PAGE : undefined),
  });
  const items = React.useMemo<ClipFeedItem[]>(() => {
    const out: ClipFeedItem[] = [];
    for (const page of q.data?.pages ?? []) {
      for (const clip of page.items) {
        const it = asFeedItem(clip);
        if (clipSource(it)) out.push(it);
      }
    }
    return out;
  }, [q.data]);
  const total = q.data?.pages[0]?.total ?? null;
  const verified = items.some((it) => it.clip.creator_verified);

  React.useLayoutEffect(() => {
    navigation.setOptions({ title: `@${creator}` });
  }, [navigation, creator]);

  // Odtwarzacz klipow to warstwa w ekranie: na czas grania bez naglowka, wstecz ja zamyka.
  React.useLayoutEffect(() => {
    navigation.setOptions({ headerShown: playing === null });
  }, [navigation, playing]);
  React.useEffect(() => {
    if (playing === null) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      setPlaying(null);
      return true;
    });
    return () => sub.remove();
  }, [playing]);

  const sendEvent = React.useCallback(
    (clipId: string, kind: 'like' | 'unlike' | 'not_interested', reason?: string) => {
      client
        .postClipEvents(sessionId.current, [{ clip_id: clipId, kind, reason, slot: 'creator' }])
        .catch(() => {});
    },
    [client],
  );

  const toggleLike = likes.toggle;
  const like = React.useCallback(
    (item: ClipFeedItem) => sendEvent(item.clip.id, toggleLike(item) ? 'like' : 'unlike'),
    [toggleLike, sendEvent],
  );

  return (
    <View style={styles.root}>
      <FlatList
        data={items}
        keyExtractor={(it) => it.clip.id}
        numColumns={COLS}
        removeClippedSubviews={false}
        columnWrapperStyle={styles.row}
        contentContainerStyle={{ padding: 8, paddingBottom: 24 }}
        ListHeaderComponent={
          <>
            {thumbsBlocked ? <ClipsUnreachableNote /> : null}
            <View style={styles.header}>
              <Text style={styles.count}>
                {total != null ? `${total} ${total === 1 ? 'clip' : 'clips'}` : `${items.length} clips`}
              </Text>
              {verified ? (
                <View style={styles.verified}>
                  <MaterialCommunityIcons name="check-decagram" size={14} color={theme.accentSecondary} />
                  <Text style={styles.verifiedText}>verified</Text>
                </View>
              ) : null}
            </View>
          </>
        }
        renderItem={({ item, index }) => (
          <Pressable style={styles.tile} onPress={() => setPlaying(index)}>
            {/* Najpierw thumb_url: RedGifs -mobile.jpg to 480x854 (~37 KB), a plakat
                1080x1920 (~120 KB) na kafelek szerokosci 1/3 ekranu; tuzin plakatow
                ladowal sie tak dlugo, ze ktos zglosil pusta siatke (a2fad93f). */}
            {item.clip.thumb_url || item.clip.poster_url ? (
              <Image
                source={{ uri: (item.clip.thumb_url || item.clip.poster_url) as string }}
                style={StyleSheet.absoluteFill}
                contentFit="cover"
                transition={100}
                onLoad={() => {
                  thumbStats.current.ok += 1;
                  setThumbsBlocked(false);
                }}
                onError={(e) => {
                  if (!clipUnreachable(e.error)) return;
                  thumbStats.current.fail += 1;
                  if (thumbStats.current.ok === 0 && thumbStats.current.fail >= 3) setThumbsBlocked(true);
                }}
              />
            ) : null}
            <View style={styles.tileFoot}>
              <Text style={styles.tileDur}>{item.clip.duration_sec ? clock(item.clip.duration_sec) : ''}</Text>
              {likes.isLiked(item) ? (
                <MaterialCommunityIcons name="heart" size={13} color={theme.accentText} />
              ) : null}
            </View>
          </Pressable>
        )}
        onEndReachedThreshold={0.4}
        onEndReached={() => {
          if (q.hasNextPage && !q.isFetchingNextPage) void q.fetchNextPage();
        }}
        ListEmptyComponent={
          q.isLoading ? (
            <ActivityIndicator color={theme.accentText} style={{ marginTop: 32 }} />
          ) : (
            <Text style={styles.empty}>No clips from this creator right now.</Text>
          )
        }
        ListFooterComponent={
          q.isFetchingNextPage ? <ActivityIndicator color={theme.accentText} style={{ margin: 16 }} /> : null
        }
      />

      {/* Warstwa w ekranie zamiast Modala: okno Modal na Androidzie nie ma FLAG_SECURE, wiec
          klipy dawaly sie zrzucac i nagrywac (przeglad kodu 2.11.2026). Wstecz zamyka. */}
      {playing !== null ? (
        <View style={[StyleSheet.absoluteFill, styles.player]}>
          <ClipPager
            items={items}
            index={playing}
            initialPage={playing}
            pagerRef={pagerRef}
            onPageSelected={setPlaying}
            soundOn={soundOn}
            onToggleSound={() => setSwipePrefs((p) => ({ ...p, soundOn: !p.soundOn }))}
            isLiked={likes.isLiked}
            onLike={like}
            onNotInterested={(it) => {
              sendEvent(it.clip.id, 'not_interested', `creator:${creator}`);
              setPlaying(null);
            }}
            onError={(i, reason) => {
              const it = items[i];
              if (!it) return;
              client
                .postClipEvents(sessionId.current, [
                  { clip_id: it.clip.id, kind: 'error', reason: reason.slice(0, 150), slot: 'creator' },
                ])
                .catch(() => {});
              if (clipGone(reason) && i + 1 < items.length) setTimeout(() => pagerRef.current?.setPage(i + 1), 600);
            }}
          />
          {/* Warstwa siega pod pasek stanu, wiec bez insetu przycisk laduje pod nim. */}
          <Pressable
            style={[styles.close, { top: insets.top + 8 }]}
            onPress={() => setPlaying(null)}
            accessibilityLabel="Close"
            hitSlop={8}
          >
            <MaterialCommunityIcons name="chevron-down" size={26} color="#fff" />
          </Pressable>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  header: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 4, paddingBottom: 10 },
  count: { color: theme.muted, fontFamily: fonts.body, fontSize: 13 },
  verified: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  verifiedText: { color: theme.accentSecondary, fontFamily: fonts.medium, fontSize: 12 },
  row: { gap: 6, marginBottom: 6 },
  tile: {
    // maxWidth, bo ostatni rzad bywa niepelny: bez tego jeden klip tworcy rozciagal
    // sie na cala szerokosc ekranu (sprawdzone na emulatorze).
    flex: 1,
    maxWidth: `${100 / COLS}%`,
    aspectRatio: 0.62,
    borderRadius: 10,
    overflow: 'hidden',
    backgroundColor: theme.card,
    justifyContent: 'flex-end',
  },
  tileFoot: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 6,
    paddingVertical: 4,
    backgroundColor: 'rgba(0,0,0,0.45)',
  },
  tileDur: { color: '#fff', fontFamily: fonts.mono, fontSize: 11 },
  empty: { color: theme.muted, textAlign: 'center', marginTop: 40, paddingHorizontal: 24, lineHeight: 20 },
  player: { flex: 1, backgroundColor: '#000' },
  close: {
    position: 'absolute',
    left: 10,
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(0,0,0,0.35)',
  },
});
