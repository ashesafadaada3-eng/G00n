/**
 * Zakladka Edge (w kodzie: Swipe): pionowy feed klipow bez konca, w stylu TikToka.
 * Nazwa od „edging": feed krotkich klipow, ktory nie ma konca. Wybor Jana 2026-09-15.
 *
 * Dane: `GET /clips/feed` przez useInfiniteQuery, kursor z serwera (seed + pozycja po
 * kluczu glownym), doladowanie przy 4 stronach od konca. Serwer pamieta kazdy podany
 * klip jako widziany, wiec nic nie wraca; „nowe rozdanie" = nowy seed = nowa sesja.
 *
 * Player: DWIE instancje `createVideoPlayer` na caly feed (aktywna + nastepna w buforze),
 * przelaczane po indeksie strony. Pager (`react-native-pager-view`, natywny snap) montuje
 * strony, komorka dostaje playera tylko gdy jest aktywna.
 *
 * Telemetria: przy opuszczeniu strony jedno z impression (z dwell) / skip / complete,
 * plus like, not_interested, autoswipe; paczki co 5 s (`SwipeTelemetry`). Z tych zdarzen
 * serwer uczy sie wag i uklada 80 % kolejnych stron.
 */
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { useIsFocused, useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import * as Haptics from 'expo-haptics';
import React from 'react';
import { ActivityIndicator, Alert, Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, View } from 'react-native';

import { useClient } from '../ClientContext';
import { ClipPager, MAX_AUTO_SKIPS, clipGone, clipSource, type ClipLeaveInfo } from '../components/swipe/ClipPager';
import { useClipLikes } from '../components/swipe/useClipLikes';
import type { RootStackParamList } from '../navigation';
import { setBarHidden } from '../lib/bottomBar';
import { useSwipePrefs } from '../lib/swipePrefs';
import { useTip } from '../lib/tips';
import { SwipeTelemetry, leaveKind, newSessionId } from '../lib/swipeTelemetry';
import { fonts, theme } from '../theme';
import type { ClipAffinityOut, ClipFeedItem, ClipOnboardingOptions } from '../types';
import { CardModal, SheetModal } from '../ui';

const PAGE_SIZE = 10;
const PREFETCH_AT = 4;
// -1 = dalej, gdy klip dogra do konca, bez stalego czasu (zgloszenie 7c287ef0, 2026-10-29).
const AUTOSWIPE_END = -1;
const AUTOSWIPE_STEPS = [0, 5, 10, AUTOSWIPE_END] as const;

/**
 * Tag, ktorym RedGifs oznacza klipy z AI (2026-10-21: 5,7 tys. z 337 tys. zywych klipow).
 * Ukrycie idzie przez blackliste tagow na serwerze (`/clips/blacklist/tag/...`), ktora
 * feed juz respektowal, tylko w apce nie bylo do niej wejscia (zgloszenie a73b69c0:
 * „Can I block AI generated stuff from Edge?"). Klipy AI bez tego tagu i tak przejda.
 */
const AI_TAG = 'ai-generated';

/** Tyle tagow przyjmuje filtr na serwerze (`_FILTER_MAX_TAGS` w app/api/clips.py). */
const FILTER_MAX_TAGS = 10;

type BlacklistItem = { kind: 'tag' | 'niche' | 'creator'; value: string };

/**
 * Od tej wagi tag/nisza liczy sie jako juz wzmocniony. Wskazanie w stroiku daje +8,
 * polubienie +5, a nocny decay ×0,97 zbija +8 ponizej 5 po ~2 tygodniach: swieze wskazanie
 * pokazujemy jako zapisane, wygasle mozna wzmocnic znowu.
 *
 * Po co: stroik otwieral sie zawsze pusty, wiec user wskazywal te same tagi przy kazdym
 * otwarciu, a kazde Apply dokladalo kolejne +8 (zgloszenie 2026-10-15: „filtry nie
 * zostaja po restarcie").
 */
const BOOSTED_MIN = 5;

interface Boosted {
  tags: Set<string>;
  niches: Set<string>;
  /** Tagi i nisze od najmocniejszej wagi, do sekcji „Your feed leans toward". */
  ordered: { value: string; niche: boolean }[];
}

function boostedFrom(a: ClipAffinityOut | undefined): Boosted {
  const pick = (d: Record<string, number> | undefined) =>
    Object.entries(d ?? {}).filter(([, w]) => w >= BOOSTED_MIN);
  const tags = pick(a?.tags);
  const niches = pick(a?.niches);
  const ordered = [
    ...tags.map(([value, w]) => ({ value, w, niche: false })),
    ...niches.map(([value, w]) => ({ value, w, niche: true })),
  ]
    .sort((x, y) => y.w - x.w)
    .map(({ value, niche }) => ({ value, niche }));
  return {
    tags: new Set(tags.map(([t]) => t)),
    niches: new Set(niches.map(([n]) => n)),
    ordered,
  };
}

export function SwipeScreen() {
  const client = useClient();
  const [prefs, setPrefs, prefsReady] = useSwipePrefs();
  const [seedKey, setSeedKey] = React.useState(0);
  const [index, setIndex] = React.useState(0);
  const likes = useClipLikes();
  const [sheetItem, setSheetItem] = React.useState<ClipFeedItem | null>(null);
  // Arkusz "Show less" zjezdza jeszcze chwile po zamknieciu, wtedy pokazuje ostatni klip.
  const lastSheetItemRef = React.useRef<ClipFeedItem | null>(null);
  if (sheetItem) lastSheetItemRef.current = sheetItem;
  const sheetShown = sheetItem ?? lastSheetItemRef.current;
  const [tuneOpen, setTuneOpen] = React.useState(false);
  const [filterOpen, setFilterOpen] = React.useState(false);
  const filterTags = React.useMemo(() => prefs.filterTags ?? [], [prefs.filterTags]);
  const filterKey = filterTags.join(',');
  // Podpowiedz o stroiku tagow dopiero po wyborze zainteresowan przy pierwszym wejsciu.
  const tuneBtnRef = React.useRef<View>(null);
  useTip('edge-tags', tuneBtnRef, { enabled: prefsReady && prefs.onboarded && !tuneOpen, delayMs: 2500 });
  const pagerRef = React.useRef<any>(null);
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  // Strona tworcy (i kazdy inny ekran na stosie) zaslania Edge: playery ida do zwolnienia.
  const isFocused = useIsFocused();

  // ---- dane ------------------------------------------------------------------------
  const feed = useInfiniteQuery({
    queryKey: ['clip-feed', seedKey, filterKey],
    queryFn: ({ pageParam }) =>
      client.getClipFeed({ cursor: (pageParam as string | null) ?? undefined, limit: PAGE_SIZE, tags: filterTags }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.items.length ? last.next_cursor : undefined),
    enabled: prefsReady,
    staleTime: Infinity,
  });
  const items = React.useMemo(() => {
    const seen = new Set<string>();
    const out: ClipFeedItem[] = [];
    for (const page of feed.data?.pages ?? []) {
      for (const it of page.items) {
        if (!seen.has(it.clip.id) && clipSource(it)) {
          seen.add(it.clip.id);
          out.push(it);
        }
      }
    }
    return out;
  }, [feed.data]);
  const servedTotal = feed.data?.pages.length ? feed.data.pages[feed.data.pages.length - 1].served_total : 0;

  React.useEffect(() => {
    if (index >= items.length - PREFETCH_AT && feed.hasNextPage && !feed.isFetchingNextPage) {
      void feed.fetchNextPage();
    }
  }, [index, items.length, feed.hasNextPage, feed.isFetchingNextPage, feed]);

  // ---- dolny pasek ----------------------------------------------------------------------
  // Jak na listach: przewijanie do przodu chowa pasek, cofniecie o klip go przywraca, na
  // pierwszym klipie jest zawsze. Zeby wrocic do innych zakladek, wystarczy cofnac sie
  // o jeden klip. Po wyjsciu z Edge pasek musi byc widoczny.
  React.useEffect(() => () => setBarHidden(false), []);
  const onPageSelected = React.useCallback(
    (next: number) => {
      if (next === 0 || next < index) setBarHidden(false);
      else if (next > index) setBarHidden(true);
      setIndex(next);
    },
    [index],
  );

  // ---- telemetria ----------------------------------------------------------------------
  const telemetry = React.useRef<SwipeTelemetry | null>(null);
  if (!telemetry.current) telemetry.current = new SwipeTelemetry(client, newSessionId());
  React.useEffect(() => {
    const t = telemetry.current!;
    t.start();
    return () => t.stop();
  }, []);

  // ---- zepsuty klip: zglos i przewin dalej ---------------------------------------------
  // Skasowany u zrodla klip dawal czarny ekran, a zejscie z niego liczylo sie jak zwykly
  // „skip" i psulo wagi tagow. Teraz idzie jako 'error' (serwer od razu sprawdza plik
  // i oznacza martwy), a zejscie z takiej strony nie trafia do telemetrii.
  const brokenRef = React.useRef<Set<string>>(new Set());
  const autoSkipsRef = React.useRef(0);
  const onClipError = React.useCallback(
    (position: number, reason: string) => {
      const it = items[position];
      if (!it) return;
      telemetry.current?.push({ clip_id: it.clip.id, kind: 'error', reason: reason.slice(0, 150), slot: it.slot, position });
      if (!clipGone(reason)) return;
      brokenRef.current.add(it.clip.id);
      if (autoSkipsRef.current >= MAX_AUTO_SKIPS) return;
      autoSkipsRef.current += 1;
      setTimeout(() => {
        if (position + 1 < items.length) pagerRef.current?.setPage(position + 1);
      }, 600);
    },
    [items],
  );

  // ---- zejscie ze strony: jedno zdarzenie z dwell ------------------------------------
  const onLeave = React.useCallback(
    (prev: number, info: ClipLeaveInfo) => {
      const left = items[prev];
      if (!left || brokenRef.current.has(left.clip.id)) return;
      autoSkipsRef.current = 0; // normalny klip po drodze: licznik przewiniec od nowa
      telemetry.current?.push({
        clip_id: left.clip.id,
        kind: leaveKind(info.dwellMs, info.loops, info.positionSec, left.clip.duration_sec),
        dwell_ms: info.dwellMs,
        slot: left.slot,
        position: prev,
      });
    },
    [items],
  );

  // AutoSwipe: po N sekundach na stronie przechodzimy dalej. Pod strona tworcy stoi,
  // inaczej przewijal klipy, ktorych nikt nie widzial, i liczyl je w telemetrii.
  React.useEffect(() => {
    if (!isFocused || prefs.autoSwipeSec <= 0 || !items[index]) return;
    const t = setTimeout(() => {
      if (index + 1 < items.length) {
        telemetry.current?.push({ clip_id: items[index].clip.id, kind: 'autoswipe', slot: items[index].slot, position: index });
        pagerRef.current?.setPage(index + 1);
      }
    }, prefs.autoSwipeSec * 1000);
    return () => clearTimeout(t);
  }, [prefs.autoSwipeSec, index, items, isFocused]);

  const onClipEnd = React.useCallback(
    (at: number) => {
      if (prefs.autoSwipeSec !== AUTOSWIPE_END || !isFocused || at !== index || !items[at]) return;
      if (at + 1 >= items.length) return;
      telemetry.current?.push({ clip_id: items[at].clip.id, kind: 'autoswipe', slot: items[at].slot, position: at });
      pagerRef.current?.setPage(at + 1);
    },
    [prefs.autoSwipeSec, isFocused, index, items],
  );

  // ---- akcje ---------------------------------------------------------------------------
  const toggleMute = React.useCallback(() => {
    setPrefs((p) => ({ ...p, soundOn: !p.soundOn }));
  }, [setPrefs]);

  const toggleLike = likes.toggle;
  const likeItem = React.useCallback(
    (item: ClipFeedItem, position: number) => {
      const nowLiked = toggleLike(item);
      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => {});
      telemetry.current?.push({ clip_id: item.clip.id, kind: nowLiked ? 'like' : 'unlike', slot: item.slot, position });
    },
    [toggleLike],
  );

  const notInterested = React.useCallback(
    (item: ClipFeedItem, reason: string, position: number) => {
      telemetry.current?.push({ clip_id: item.clip.id, kind: 'not_interested', reason, slot: item.slot, position });
      void telemetry.current?.flush();
      setSheetItem(null);
      if (position + 1 < items.length) pagerRef.current?.setPage(position + 1);
    },
    [items.length],
  );

  const newDeal = React.useCallback(() => {
    telemetry.current?.stop();
    telemetry.current = new SwipeTelemetry(client, newSessionId());
    telemetry.current.start();
    setBarHidden(false);
    setIndex(0);
    setSeedKey((k) => k + 1);
  }, [client]);

  const cycleAutoSwipe = React.useCallback(() => {
    setPrefs((p) => {
      const i = AUTOSWIPE_STEPS.indexOf(p.autoSwipeSec as (typeof AUTOSWIPE_STEPS)[number]);
      return { ...p, autoSwipeSec: AUTOSWIPE_STEPS[(i + 1) % AUTOSWIPE_STEPS.length] };
    });
  }, [setPrefs]);

  // ---- onboarding ------------------------------------------------------------------------
  const options = useQuery({
    queryKey: ['clip-onboarding-options'],
    queryFn: () => client.getClipOnboardingOptions(),
    enabled: prefsReady && (!prefs.onboarded || tuneOpen || filterOpen),
    staleTime: 10 * 60 * 1000,
  });
  // Zapisane wagi do stroika: pokazuje, co juz jest wzmocnione, i nie pozwala dolozyc
  // drugiego +8 do tego samego tagu. Ladowane przy kazdym otwarciu (wagi zmienia tez
  // ogladanie i nocny decay).
  const queryClient = useQueryClient();
  const affinity = useQuery({
    queryKey: ['clip-affinity'],
    queryFn: () => client.getClipAffinity(),
    enabled: tuneOpen,
    staleTime: 0,
  });
  const boosted = React.useMemo(() => boostedFrom(affinity.data), [affinity.data]);

  // Ukryte tagi (blacklista na serwerze). Zmiana w trakcie otwartego arkusza konczy sie
  // nowym rozdaniem przy zamknieciu, bo juz pobrane strony feedu maja jeszcze stare klipy.
  // Ladowane od wejscia do Edge: przy ladowaniu dopiero z arkuszem przelacznik AI
  // przeskakiwal na oczach z „wylaczony" na „wlaczony".
  const blacklist = useQuery({
    queryKey: ['clip-blacklist'],
    queryFn: () => client.getClipBlacklist(),
    enabled: prefsReady,
    staleTime: 0,
  });
  const hiddenTags = React.useMemo(
    () => new Set((blacklist.data ?? []).filter((b) => b.kind === 'tag').map((b) => b.value)),
    [blacklist.data],
  );
  const hiddenChanged = React.useRef(false);
  const setTagsHidden = React.useCallback(
    async (tags: string[], hide: boolean): Promise<boolean> => {
      const key = ['clip-blacklist'];
      const prev = queryClient.getQueryData<BlacklistItem[]>(key) ?? [];
      const rest = prev.filter((b) => !(b.kind === 'tag' && tags.includes(b.value)));
      queryClient.setQueryData<BlacklistItem[]>(
        key,
        hide ? [...rest, ...tags.map((value) => ({ kind: 'tag' as const, value }))] : rest,
      );
      hiddenChanged.current = true;
      try {
        for (const t of tags) {
          if (hide) await client.addClipBlacklist('tag', t);
          else await client.removeClipBlacklist('tag', t);
        }
        return true;
      } catch {
        queryClient.setQueryData(key, prev);
        Alert.alert('Could not save', 'Check your connection and try again.');
        return false;
      }
    },
    [client, queryClient],
  );

  // Dostrojenie juz w trakcie: te same wagi co przy pierwszym wejsciu, potem nowe
  // rozdanie, zeby zmiana byla widoczna od razu, a nie po wyczerpaniu biezacych stron.
  const tuneFeed = React.useCallback(
    async (tags: string[], niches: string[]) => {
      try {
        await client.postClipOnboarding({ tags, niches });
      } catch {
        // brak sieci: wagi dojda przy kolejnej probie, feed i tak uczy sie z ogladania
      }
      void queryClient.invalidateQueries({ queryKey: ['clip-affinity'] });
      newDeal();
    },
    [client, queryClient, newDeal],
  );

  // DELETE /clips/affinity bez `seen`: kasuje wagi (wskazane i wyuczone), widziane klipy
  // dalej nie wracaja. Endpoint byl, ale w apce nie bylo do niego wejscia.
  const resetBoosts = React.useCallback(() => {
    Alert.alert(
      'Reset boosts?',
      'This clears the tags you boosted and everything the feed learned from what you watched. Clips you have already seen stay hidden.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Reset',
          style: 'destructive',
          onPress: async () => {
            try {
              await client.resetClipAffinity(false);
            } catch {
              Alert.alert('Reset failed', 'Check your connection and try again.');
              return;
            }
            void queryClient.invalidateQueries({ queryKey: ['clip-affinity'] });
            setTuneOpen(false);
            newDeal();
          },
        },
      ],
    );
  }, [client, queryClient, newDeal]);

  // Filtr zmienia klucz feedu, a nowe rozdanie zeruje indeks i sesje telemetrii.
  const applyFilter = React.useCallback(
    (tags: string[]) => {
      setFilterOpen(false);
      if (tags.join(',') === filterKey) return;
      setPrefs((p) => ({ ...p, filterTags: tags }));
      newDeal();
    },
    [filterKey, setPrefs, newDeal],
  );

  const finishOnboarding = React.useCallback(
    async (tags: string[], niches: string[]) => {
      if (tags.length || niches.length) {
        try {
          await client.postClipOnboarding({ tags, niches });
        } catch {
          // wagi doucza sie z ogladania, onboarding to tylko start
        }
      }
      setPrefs((p) => ({ ...p, onboarded: true }));
      newDeal();
    },
    [client, setPrefs, newDeal],
  );

  // ---- render --------------------------------------------------------------------------
  return (
    <View style={styles.root}>
      {items.length ? (
        <ClipPager
          items={items}
          index={index}
          pagerRef={pagerRef}
          onPageSelected={onPageSelected}
          onLeave={onLeave}
          soundOn={prefs.soundOn}
          onToggleSound={toggleMute}
          isLiked={likes.isLiked}
          onLike={likeItem}
          onNotInterested={(it) => setSheetItem(it)}
          onCreatorPress={(creator) => navigation.navigate('ClipCreator', { creator })}
          onError={onClipError}
          onClipEnd={onClipEnd}
          suspended={!isFocused}
        />
      ) : feed.isLoading ? (
        <View style={styles.center}>
          <ActivityIndicator color={theme.accentText} />
        </View>
      ) : filterTags.length ? (
        <View style={styles.center}>
          <Text style={styles.centerTitle}>No more clips with these tags</Text>
          <Text style={styles.centerText}>
            You have seen everything we have with {filterTags.map((t) => `#${t}`).join(', ')}. Pick other tags or clear the filter.
          </Text>
          <View style={styles.onboardRow}>
            <Pressable onPress={() => setFilterOpen(true)} style={styles.secondaryBtn}>
              <Text style={styles.secondaryBtnText}>Change tags</Text>
            </Pressable>
            <Pressable onPress={() => applyFilter([])} style={styles.primaryBtn}>
              <Text style={styles.primaryBtnText}>Clear filter</Text>
            </Pressable>
          </View>
        </View>
      ) : (
        <View style={styles.center}>
          <Text style={styles.centerTitle}>Nothing new right now</Text>
          <Text style={styles.centerText}>You have seen everything we have for now. Pull a new deal or come back later.</Text>
          <Pressable onPress={newDeal} style={styles.primaryBtn}>
            <Text style={styles.primaryBtnText}>New deal</Text>
          </Pressable>
        </View>
      )}

      {/* Gorny pasek: licznik + sterowanie */}
      <View style={styles.topBar} pointerEvents="box-none">
        <View style={styles.pill}>
          <Text style={styles.pillText}>{servedTotal} seen</Text>
        </View>
        {filterTags.length ? (
          <Pressable
            onPress={() => setFilterOpen(true)}
            style={[styles.pill, styles.filterPill]}
            accessibilityLabel={`Filter: ${filterTags.join(', ')}. Tap to change.`}
          >
            <Text style={styles.pillText} numberOfLines={1}>
              #{filterTags[0]}
              {filterTags.length > 1 ? ` +${filterTags.length - 1}` : ''}
            </Text>
            <Pressable onPress={() => applyFilter([])} hitSlop={10} accessibilityLabel="Clear filter" style={styles.filterClear}>
              <MaterialCommunityIcons name="close" size={14} color="#fff" />
            </Pressable>
          </Pressable>
        ) : null}
        <View style={{ flex: 1 }} />
        <Pressable
          onPress={() => setFilterOpen(true)}
          style={[styles.topBtn, filterTags.length ? styles.topBtnActive : null]}
          accessibilityLabel="Filter by tags"
        >
          <MaterialCommunityIcons name="filter-variant" size={22} color="#fff" />
        </Pressable>
        <Pressable onPress={cycleAutoSwipe} style={styles.topBtn} accessibilityLabel="AutoSwipe">
          <MaterialCommunityIcons name={prefs.autoSwipeSec ? 'play-speed' : 'pause-circle-outline'} size={22} color="#fff" />
          {prefs.autoSwipeSec ? (
            <Text style={styles.topBtnLabel}>
              {prefs.autoSwipeSec === AUTOSWIPE_END ? 'end' : `${prefs.autoSwipeSec}s`}
            </Text>
          ) : null}
        </Pressable>
        {/* Dzwiek ma JEDEN przycisk: ten w kolumnie po prawej, przy kciuku (uwaga Jana
            2026-09-16, byly dwa). Tapniecie w wideo dalej przelacza. Tu za to wejscie do
            stroika feedu, bo po starcie nie bylo jak dolozyc tagow. Ikona tagu zamiast
            suwakow: suwaki obiecywaly filtr, a to wzmocnienie wag (2026-10-15). */}
        <View ref={tuneBtnRef} collapsable={false}>
          <Pressable onPress={() => setTuneOpen(true)} style={styles.topBtn} accessibilityLabel="Boost tags">
            <MaterialCommunityIcons name="tag-heart-outline" size={22} color="#fff" />
          </Pressable>
        </View>
        <Pressable onPress={newDeal} style={styles.topBtn} accessibilityLabel="New deal">
          <MaterialCommunityIcons name="refresh" size={22} color="#fff" />
        </Pressable>
      </View>

      {/* Koniec klipow z filtra: pager nie da przewinac dalej, wiec mowimy wprost dlaczego. */}
      {filterTags.length > 0 && items.length > 0 && index >= items.length - 1 && !feed.hasNextPage && !feed.isFetching ? (
        <View style={styles.endBanner}>
          <Text style={styles.endBannerText}>That's all with these tags</Text>
          <Pressable onPress={() => setFilterOpen(true)} hitSlop={8} accessibilityRole="button">
            <Text style={styles.endBannerLink}>Change</Text>
          </Pressable>
          <Pressable onPress={() => applyFilter([])} hitSlop={8} accessibilityRole="button">
            <Text style={styles.endBannerLink}>Clear</Text>
          </Pressable>
        </View>
      ) : null}

      {/* Arkusz „nie interesuje" */}
      {/* W trakcie zamykania sheetItem jest juz null, arkusz pokazuje ostatni klip, az zjedzie. */}
      <SheetModal visible={!!sheetItem} onRequestClose={() => setSheetItem(null)}>
        {sheetShown ? (
          <View style={styles.sheet}>
            <Text style={styles.sheetTitle}>Show less of this</Text>
            <View style={styles.chipsWrap}>
              {sheetShown.clip.creator ? (
                <Chip label={`@${sheetShown.clip.creator}`} onPress={() => notInterested(sheetShown, `creator:${sheetShown.clip.creator}`, index)} />
              ) : null}
              {sheetShown.clip.tags.slice(0, 6).map((t) => (
                <Chip key={t} label={`#${t}`} onPress={() => notInterested(sheetShown, `tag:${t}`, index)} />
              ))}
              {sheetShown.clip.niches.slice(0, 2).map((n) => (
                <Chip key={n} label={n} onPress={() => notInterested(sheetShown, `niche:${n}`, index)} />
              ))}
              <Chip label="Seen it already" onPress={() => notInterested(sheetShown, 'seen_it', index)} />
            </View>
            {sheetShown.clip.creator ? (
              <Pressable
                style={styles.blockBtn}
                onPress={() => {
                  const c = sheetShown.clip.creator!;
                  client.addClipBlacklist('creator', c).catch(() => {});
                  notInterested(sheetShown, `creator:${c}`, index);
                }}
              >
                <MaterialCommunityIcons name="account-cancel-outline" size={18} color={theme.accentText} />
                <Text style={styles.blockText}>Never show @{sheetShown.clip.creator} again</Text>
              </Pressable>
            ) : null}
            {sheetShown.clip.tags.includes(AI_TAG) ? (
              <Pressable
                style={styles.blockBtn}
                onPress={() => {
                  notInterested(sheetShown, `tag:${AI_TAG}`, index);
                  void setTagsHidden([AI_TAG], true).then((ok) => {
                    hiddenChanged.current = false;
                    if (ok) newDeal();
                  });
                }}
              >
                <MaterialCommunityIcons name="robot-off-outline" size={18} color={theme.accentText} />
                <Text style={styles.blockText}>Never show AI-generated clips</Text>
              </Pressable>
            ) : null}
          </View>
        ) : null}
      </SheetModal>

      {/* Wybor zainteresowan: przy pierwszym wejsciu i pozniej spod ikony stroika */}
      <OnboardingModal
        visible={prefsReady && !prefs.onboarded && !!options.data}
        options={options.data}
        onDone={finishOnboarding}
      />
      <FilterModal
        visible={filterOpen}
        current={filterTags}
        popular={options.data?.tags}
        hiddenTags={hiddenTags}
        onApply={applyFilter}
        onClose={() => setFilterOpen(false)}
      />
      <OnboardingModal
        visible={tuneOpen}
        loading={!options.data || affinity.isPending}
        options={options.data}
        tune
        boosted={boosted}
        onReset={resetBoosts}
        hiddenTags={blacklist.data ? hiddenTags : undefined}
        onSetHidden={setTagsHidden}
        onDone={(tags, niches) => {
          setTuneOpen(false);
          const changed = hiddenChanged.current;
          hiddenChanged.current = false;
          if (tags.length || niches.length) void tuneFeed(tags, niches);
          else if (changed) newDeal();
        }}
      />
    </View>
  );
}

function Chip({
  label,
  onPress,
  selected,
  boosted,
  hidden,
}: {
  label: string;
  onPress?: () => void;
  selected?: boolean;
  /** Juz zapisane na serwerze: obwodka zamiast wypelnienia, bez stukniecia (drugie +8). */
  boosted?: boolean;
  /** Ukryty tag w zakladce Hide: stukniecie przywraca. */
  hidden?: boolean;
}) {
  return (
    <Pressable
      onPress={onPress}
      disabled={boosted || !onPress}
      accessibilityState={{ selected: selected || boosted, disabled: boosted }}
      accessibilityHint={boosted ? 'Already boosted' : hidden ? 'Tap to show it again' : undefined}
      style={[styles.chip, selected && styles.chipSelected, boosted && styles.chipBoosted, hidden && styles.chipBoosted]}
    >
      <Text style={[styles.chipText, selected && styles.chipTextSelected]} numberOfLines={1}>
        {label}
      </Text>
    </Pressable>
  );
}

/** Kopia zbioru z dodanym albo usunietym `value` (do setState). */
function toggledIn(set: Set<string>, value: string): Set<string> {
  const n = new Set(set);
  if (n.has(value)) n.delete(value);
  else n.add(value);
  return n;
}

function OnboardingModal({
  visible,
  options,
  onDone,
  tune,
  boosted,
  onReset,
  loading,
  hiddenTags,
  onSetHidden,
}: {
  visible: boolean;
  options: ClipOnboardingOptions | undefined;
  /** Ukryte tagi (tylko stroik): zakladka Hide i przelacznik AI. */
  hiddenTags?: Set<string>;
  /** Zapis od razu na serwerze, bez czekania na zamkniecie arkusza. */
  onSetHidden?: (tags: string[], hide: boolean) => Promise<boolean>;
  /** Wagi/tagi jeszcze w drodze: arkusz juz widac, w srodku krecolek. Bez tego
   *  przycisk wygladal na martwy, bo arkusz czekal z otwarciem na odpowiedz. */
  loading?: boolean;
  onDone: (tags: string[], niches: string[]) => void;
  /** true = otwarte z zakladki (dostrajanie), false = pierwsze wejscie. */
  tune?: boolean;
  /** Zapisane wagi (tylko stroik). Wzmocnionych nie da sie wskazac drugi raz. */
  boosted?: Boosted;
  onReset?: () => void;
}) {
  const client = useClient();
  const [picked, setPicked] = React.useState<Set<string>>(new Set());
  const [pickedNiches, setPickedNiches] = React.useState<Set<string>>(new Set());
  const [q, setQ] = React.useState('');
  const [debouncedQ, setDebouncedQ] = React.useState('');
  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);
  // Kazde otwarcie od czysta: wybory z poprzedniego razu sa juz na serwerze i wracaja jako
  // „boosted". Wczesniej zostawaly zaznaczone tylko do wyjscia z zakladki, co wygladalo
  // jak filtr, ktory raz sie trzyma, a raz nie.
  const [mode, setMode] = React.useState<'boost' | 'hide'>('boost');
  const [toHide, setToHide] = React.useState<Set<string>>(new Set());
  React.useEffect(() => {
    if (!visible) return;
    setPicked(new Set());
    setPickedNiches(new Set());
    setToHide(new Set());
    setMode('boost');
    setQ('');
  }, [visible]);
  const hidden = hiddenTags ?? new Set<string>();
  const hideMode = !!tune && mode === 'hide';
  // Szukanie idzie po CALYM slowniku tagow (1,7 tys.), bo sama czolowka go nie miesci:
  // "anal" jest dopiero 27. co do liczby klipow i wypadal z listy (uwaga Jana 2026-09-16).
  const search = useQuery({
    queryKey: ['clip-onboarding-search', debouncedQ],
    queryFn: () => client.getClipOnboardingOptions(debouncedQ),
    enabled: visible && debouncedQ.length >= 2,
    staleTime: 5 * 60 * 1000,
  });
  const searching = debouncedQ.length >= 2;
  const boostedTags = boosted?.tags ?? new Set<string>();
  const boostedNiches = boosted?.niches ?? new Set<string>();
  const showBoosted = !!tune && !hideMode && !searching && !!boosted && boosted.ordered.length > 0;
  // Bez szukania wzmocnione sa w sekcji u gory, wiec z listy ponizej znikaja (bez
  // duplikatow). W wynikach szukania zostaja, oznaczone jako juz wzmocnione. Ukryte
  // znikaja z obu zakladek, w Hide maja wlasna sekcje.
  const tags = (
    searching
      ? (search.data?.tags ?? [])
      : (options?.tags ?? []).filter((t) => !showBoosted || !boostedTags.has(t.value))
  ).filter((t) => !hidden.has(t.value));
  const niches =
    searching || hideMode
      ? []
      : (options?.niches ?? []).filter((n) => !showBoosted || !boostedNiches.has(n.value)).slice(0, 12);
  const toggleHide = (t: string) => setToHide((s) => toggledIn(s, t));
  const toggle = (t: string) => setPicked((s) => toggledIn(s, t));
  const toggleNiche = (t: string) => setPickedNiches((s) => toggledIn(s, t));
  const total = picked.size + pickedNiches.size;
  return (
    <CardModal visible={visible}>
      <View style={styles.onboardBackdrop}>
        <View style={styles.onboardCard}>
          <Text style={styles.sheetTitle}>{tune ? 'Tags' : 'What do you want to see?'}</Text>
          {tune && onSetHidden ? (
            <View style={styles.aiRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.aiTitle}>Hide AI-generated clips</Text>
                <Text style={styles.aiHint}>Works on clips their creators tagged as AI.</Text>
              </View>
              <Switch
                value={hidden.has(AI_TAG)}
                disabled={!hiddenTags}
                onValueChange={(v) => void onSetHidden([AI_TAG], v)}
                trackColor={{ true: theme.accent, false: theme.border }}
                thumbColor={theme.fg}
                accessibilityLabel="Hide AI-generated clips"
              />
            </View>
          ) : null}
          {tune && onSetHidden ? (
            <View style={styles.modeRow}>
              {(['boost', 'hide'] as const).map((m) => (
                <Pressable
                  key={m}
                  onPress={() => setMode(m)}
                  style={[styles.modeBtn, mode === m && styles.modeBtnActive]}
                  accessibilityRole="tab"
                  accessibilityState={{ selected: mode === m }}
                >
                  <Text style={[styles.modeText, mode === m && styles.modeTextActive]}>{m === 'boost' ? 'Boost' : 'Hide'}</Text>
                </Pressable>
              ))}
            </View>
          ) : null}
          <Text style={styles.centerText}>
            {hideMode
              ? 'Clips with a hidden tag never show up in Edge. Tap a hidden tag to bring it back.'
              : tune
                ? 'Boosted tags show up more often. Boosts are saved and fade over a few weeks. Other clips still get mixed in, and the feed keeps learning from what you watch.'
                : 'Pick three or more, or search for anything that is not on the list. The feed learns from what you watch anyway, this only gives it a head start.'}
          </Text>
          {loading ? (
            <ActivityIndicator style={styles.tuneLoading} color={theme.accent} />
          ) : null}
          <TextInput
            style={styles.search}
            value={q}
            onChangeText={setQ}
            placeholder="search tags..."
            placeholderTextColor={theme.muted}
            autoCapitalize="none"
            autoCorrect={false}
          />
          <ScrollView style={styles.onboardScroll} keyboardShouldPersistTaps="handled">
            {showBoosted ? (
              <>
                <Text style={styles.sectionLabel}>Your feed leans toward</Text>
                <View style={styles.chipsWrap}>
                  {boosted!.ordered.map((b) => (
                    <Chip key={`${b.niche ? 'n' : 't'}:${b.value}`} label={b.niche ? b.value : `#${b.value}`} boosted />
                  ))}
                </View>
                {onReset ? (
                  <Pressable onPress={onReset} style={styles.resetLink} accessibilityRole="button">
                    <Text style={styles.resetLinkText}>Reset boosts</Text>
                  </Pressable>
                ) : null}
                <Text style={styles.sectionLabel}>Boost more</Text>
              </>
            ) : null}
            {hideMode && hidden.size > 0 && !searching ? (
              <>
                <Text style={styles.sectionLabel}>Hidden</Text>
                <View style={styles.chipsWrap}>
                  {[...hidden].map((t) => (
                    <Chip key={`h:${t}`} label={`#${t}  ✕`} hidden onPress={() => void onSetHidden?.([t], false)} />
                  ))}
                </View>
                <Text style={styles.sectionLabel}>Hide more</Text>
              </>
            ) : null}
            <View style={styles.chipsWrap}>
              {tags.map((t) =>
                hideMode ? (
                  <Chip key={t.value} label={`#${t.value}`} selected={toHide.has(t.value)} onPress={() => toggleHide(t.value)} />
                ) : (
                  <Chip
                    key={t.value}
                    label={`#${t.value}`}
                    selected={picked.has(t.value)}
                    boosted={boostedTags.has(t.value)}
                    onPress={() => toggle(t.value)}
                  />
                ),
              )}
              {searching && !search.isLoading && tags.length === 0 ? (
                <Text style={styles.centerText}>Nothing matches that.</Text>
              ) : null}
              {niches.map((n) => (
                <Chip
                  key={n.value}
                  label={n.value}
                  selected={pickedNiches.has(n.value)}
                  boosted={boostedNiches.has(n.value)}
                  onPress={() => toggleNiche(n.value)}
                />
              ))}
            </View>
          </ScrollView>
          <View style={styles.onboardRow}>
            <Pressable onPress={() => onDone([], [])} style={styles.secondaryBtn}>
              <Text style={styles.secondaryBtnText}>{tune ? 'Close' : 'Skip'}</Text>
            </Pressable>
            {hideMode ? (
              <Pressable
                onPress={() => {
                  const list = [...toHide];
                  setToHide(new Set());
                  void onSetHidden?.(list, true);
                }}
                disabled={toHide.size === 0}
                style={[styles.primaryBtn, toHide.size === 0 && { opacity: 0.4 }]}
              >
                <Text style={styles.primaryBtnText}>
                  Hide
                  {toHide.size ? ` (${toHide.size})` : ''}
                </Text>
              </Pressable>
            ) : (
              <Pressable
                onPress={() => onDone([...picked], [...pickedNiches])}
                disabled={tune ? total === 0 : total < 3}
                style={[styles.primaryBtn, (tune ? total === 0 : total < 3) && { opacity: 0.4 }]}
              >
                <Text style={styles.primaryBtnText}>
                  {tune ? 'Boost' : 'Start'}
                  {total ? ` (${total})` : ''}
                </Text>
              </Pressable>
            )}
          </View>
        </View>
      </View>
    </CardModal>
  );
}

/**
 * Filtr Edge: twardy, w odroznieniu od „Boost tags" (wagi). Feed bierze tylko klipy z co
 * najmniej jednym z wybranych tagow, az sie skoncza (zgloszenie 03d426e1, 2026-10-11). Wybor
 * zostaje w ustawieniach Edge do wyczyszczenia.
 */
function FilterModal({
  visible,
  current,
  popular,
  hiddenTags,
  onApply,
  onClose,
}: {
  visible: boolean;
  current: string[];
  popular: { value: string; count: number }[] | undefined;
  hiddenTags: Set<string>;
  onApply: (tags: string[]) => void;
  onClose: () => void;
}) {
  const client = useClient();
  const [picked, setPicked] = React.useState<string[]>([]);
  const [q, setQ] = React.useState('');
  const [debouncedQ, setDebouncedQ] = React.useState('');
  React.useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);
  React.useEffect(() => {
    if (!visible) return;
    setPicked(current);
    setQ('');
  }, [visible, current]);
  const searching = debouncedQ.length >= 2;
  const search = useQuery({
    queryKey: ['clip-onboarding-search', debouncedQ],
    queryFn: () => client.getClipOnboardingOptions(debouncedQ),
    enabled: visible && searching,
    staleTime: 5 * 60 * 1000,
  });
  const list = (searching ? (search.data?.tags ?? []) : (popular ?? [])).filter(
    (t) => !hiddenTags.has(t.value) && !picked.includes(t.value),
  );
  const full = picked.length >= FILTER_MAX_TAGS;
  const toggle = (t: string) =>
    setPicked((p) => (p.includes(t) ? p.filter((x) => x !== t) : p.length >= FILTER_MAX_TAGS ? p : [...p, t]));
  return (
    <CardModal visible={visible}>
      <View style={styles.onboardBackdrop}>
        <View style={styles.onboardCard}>
          <Text style={styles.sheetTitle}>Filter</Text>
          <Text style={styles.centerText}>
            Only clips with at least one of these tags. The feed still puts the ones you like first. Hidden tags stay hidden.
          </Text>
          <TextInput
            style={styles.search}
            value={q}
            onChangeText={setQ}
            placeholder="search tags..."
            placeholderTextColor={theme.muted}
            autoCapitalize="none"
            autoCorrect={false}
          />
          <ScrollView style={styles.onboardScroll} keyboardShouldPersistTaps="handled">
            {picked.length ? (
              <>
                <Text style={styles.sectionLabel}>Showing only</Text>
                <View style={styles.chipsWrap}>
                  {picked.map((t) => (
                    <Chip key={`p:${t}`} label={`#${t}  ✕`} selected onPress={() => toggle(t)} />
                  ))}
                </View>
                <Text style={styles.sectionLabel}>{full ? `Up to ${FILTER_MAX_TAGS} tags` : 'Add more'}</Text>
              </>
            ) : null}
            {(searching && search.isLoading) || (!popular && !searching) ? (
              <ActivityIndicator style={styles.tuneLoading} color={theme.accent} />
            ) : null}
            <View style={styles.chipsWrap}>
              {list.map((t) => (
                <Chip key={t.value} label={`#${t.value}`} onPress={full ? undefined : () => toggle(t.value)} />
              ))}
              {searching && !search.isLoading && list.length === 0 ? (
                <Text style={styles.centerText}>Nothing matches that.</Text>
              ) : null}
            </View>
          </ScrollView>
          <View style={styles.onboardRow}>
            {current.length ? (
              <Pressable onPress={() => onApply([])} style={styles.secondaryBtn}>
                <Text style={styles.secondaryBtnText}>Clear</Text>
              </Pressable>
            ) : null}
            <Pressable onPress={onClose} style={styles.secondaryBtn}>
              <Text style={styles.secondaryBtnText}>Close</Text>
            </Pressable>
            <Pressable onPress={() => onApply(picked)} style={styles.primaryBtn}>
              <Text style={styles.primaryBtnText}>{picked.length ? `Show (${picked.length})` : 'Show all'}</Text>
            </Pressable>
          </View>
        </View>
      </View>
    </CardModal>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#000' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 28, backgroundColor: theme.bg },
  centerTitle: { color: theme.fg, fontFamily: fonts.display, fontSize: 18, marginTop: 12, textAlign: 'center' },
  centerText: { color: theme.muted, fontFamily: fonts.body, fontSize: 14, marginTop: 8, textAlign: 'center', lineHeight: 20 },
  topBar: { position: 'absolute', top: 6, left: 10, right: 6, flexDirection: 'row', alignItems: 'center' },
  pill: { backgroundColor: 'rgba(0,0,0,0.35)', borderRadius: 12, paddingHorizontal: 10, paddingVertical: 4 },
  pillText: { color: '#fff', fontFamily: fonts.mono, fontSize: 12 },
  topBtn: { flexDirection: 'row', alignItems: 'center', padding: 8, marginLeft: 2, borderRadius: 18, backgroundColor: 'rgba(0,0,0,0.28)' },
  topBtnLabel: { color: '#fff', fontFamily: fonts.mono, fontSize: 11, marginLeft: 3 },
  topBtnActive: { backgroundColor: theme.accent },
  filterPill: { flexDirection: 'row', alignItems: 'center', marginLeft: 6, maxWidth: 150, backgroundColor: `${theme.accent}cc` },
  filterClear: { marginLeft: 6 },
  endBanner: {
    position: 'absolute',
    top: 62,
    alignSelf: 'center',
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: 'rgba(0,0,0,0.6)',
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 8,
  },
  endBannerText: { color: '#fff', fontFamily: fonts.medium, fontSize: 13 },
  endBannerLink: { color: '#fff', fontFamily: fonts.display, fontSize: 13, marginLeft: 14, textDecorationLine: 'underline' },
  sheet: { backgroundColor: theme.card, padding: 18, paddingBottom: 28, borderTopLeftRadius: 18, borderTopRightRadius: 18 },
  sheetTitle: { color: theme.fg, fontFamily: fonts.display, fontSize: 17, marginBottom: 10 },
  chipsWrap: { flexDirection: 'row', flexWrap: 'wrap' },
  chip: { borderRadius: 14, paddingHorizontal: 12, paddingVertical: 7, marginRight: 8, marginBottom: 8, backgroundColor: theme.bgElevated, borderWidth: 1, borderColor: theme.border },
  chipSelected: { backgroundColor: theme.accent, borderColor: theme.accent },
  chipText: { color: theme.fg, fontFamily: fonts.medium, fontSize: 13 },
  chipTextSelected: { color: '#fff' },
  // Zapisane: obwodka accentText + delikatny tint (jak aktywne pigulki w ui.tsx), tekst fg,
  // bo accentText jako tekst na karcie nie przechodzi kontrastu 4,5:1.
  chipBoosted: { borderColor: theme.accentText, backgroundColor: `${theme.accent}26` },
  sectionLabel: { color: theme.muted, fontFamily: fonts.medium, fontSize: 13, marginTop: 4, marginBottom: 8 },
  tuneLoading: { marginVertical: 12 },
  aiRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 8, marginBottom: 6 },
  aiTitle: { color: theme.fg, fontFamily: fonts.medium, fontSize: 15 },
  aiHint: { color: theme.muted, fontFamily: fonts.body, fontSize: 12, marginTop: 2 },
  modeRow: { flexDirection: 'row', backgroundColor: theme.bgElevated, borderRadius: 12, padding: 3, marginBottom: 4 },
  modeBtn: { flex: 1, alignItems: 'center', paddingVertical: 7, borderRadius: 10 },
  modeBtnActive: { backgroundColor: theme.accent },
  modeText: { color: theme.muted, fontFamily: fonts.medium, fontSize: 14 },
  modeTextActive: { color: '#fff' },
  resetLink: { alignSelf: 'flex-start', paddingVertical: 6, marginBottom: 10 },
  resetLinkText: { color: theme.muted, fontFamily: fonts.medium, fontSize: 13, textDecorationLine: 'underline' },
  blockBtn: { flexDirection: 'row', alignItems: 'center', marginTop: 8, paddingVertical: 8 },
  blockText: { color: theme.accentText, fontFamily: fonts.medium, fontSize: 14, marginLeft: 8 },
  // Przyciemnienie robi CardModal (animowane).
  onboardBackdrop: { flex: 1, justifyContent: 'center', padding: 18 },
  onboardCard: { backgroundColor: theme.card, borderRadius: 18, padding: 18, maxHeight: '90%' },
  onboardScroll: { maxHeight: 300, flexShrink: 1 },
  onboardRow: { flexDirection: 'row', justifyContent: 'flex-end', marginTop: 12 },
  search: {
    marginTop: 12,
    marginBottom: 10,
    height: 42,
    borderRadius: 12,
    paddingHorizontal: 12,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
    color: theme.fg,
    fontFamily: fonts.body,
    fontSize: 15,
  },
  primaryBtn: { backgroundColor: theme.accent, borderRadius: 14, paddingHorizontal: 18, paddingVertical: 10, marginLeft: 10, marginTop: 8 },
  primaryBtnText: { color: '#fff', fontFamily: fonts.display, fontSize: 15 },
  secondaryBtn: { borderRadius: 14, paddingHorizontal: 14, paddingVertical: 10, marginTop: 8 },
  secondaryBtnText: { color: theme.muted, fontFamily: fonts.medium, fontSize: 15 },
});
