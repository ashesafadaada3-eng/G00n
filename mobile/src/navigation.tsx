import {
  DefaultTheme,
  NavigationContainer,
  useFocusEffect,
  useNavigationContainerRef,
} from '@react-navigation/native';
import { setBarHidden } from './lib/bottomBar';
import { BugReportFAB } from './components/BugReportFAB';
import { BottomTabsBar } from './components/BottomTabsBar';
import { TopTab, visibleTabs } from './lib/tabs';
import { usePreferences } from './PreferencesContext';
import { SwipeScreen } from './screens/SwipeScreen';
import { GoonClient } from './api';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { Screen, ScreenContainer } from 'react-native-screens';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { AppLockSettingsScreen } from './screens/AppLockSettingsScreen';
import { BlacklistScreen } from './screens/BlacklistScreen';
import { ClipCreatorScreen } from './screens/ClipCreatorScreen';
import { DiagnosticBrowserScreen } from './screens/DiagnosticBrowserScreen';
import { DonateScreen } from './screens/DonateScreen';
import { FavoritesScreen } from './screens/FavoritesScreen';
import { WatchLaterScreen } from './screens/WatchLaterScreen';
import { MovieDetailScreen } from './screens/MovieDetailScreen';
import { MoviesScreen } from './screens/MoviesScreen';
import { PerformerScenesScreen } from './screens/PerformerScenesScreen';
import { PerformersScreen } from './screens/PerformersScreen';
import { PlayerScreen } from './screens/PlayerScreen';
import { ScenesScreen } from './screens/ScenesScreen';
import { SceneDetailScreen } from './screens/SceneDetailScreen';
import { SiteScenesScreen } from './screens/SiteScenesScreen';
import { SitesScreen } from './screens/SitesScreen';
import { StudioMoviesScreen } from './screens/StudioMoviesScreen';
import { StudioScenesScreen } from './screens/StudioScenesScreen';
import { SupporterScreen } from './screens/SupporterScreen';
import { TagScenesScreen } from './screens/TagScenesScreen';
import { TagsScreen } from './screens/TagsScreen';
import { fonts, theme } from './theme';
import { sentryNavigation } from './lib/sentryTracing';
import { ComicDetailScreen } from './screens/ComicDetailScreen';
import { ComicReaderScreen } from './screens/ComicReaderScreen';
import { ComicListScreen, ComicsScreen } from './screens/ComicsScreen';

export type RootStackParamList = {
  // `tab` odkłada HomeScreen (setParams) wyłącznie po to, żeby BugReportFAB wiedział,
  // na której zakładce user był: zakładki to stan lokalny, nie osobne trasy.
  Scenes: { tab?: string } | undefined;
  // `origin`: raw playback_source.origin (np. 'tube:hqpornercom'). Idzie do
  // listScenes({origin}), backend robi substring match. `name`: display name
  // do title bara (np. 'hqporner.com').
  SiteScenes: { origin: string; name: string };
  // autoplay: przycisk Play na plakacie, od razu pierwszy (najszybszy) link (19.11.2026).
  MovieDetail: { id: string; autoplay?: boolean };
  // Komiksy (26.11.2026): szczegoly, czytnik (page = strona wznowienia, od 0) i lista tagu/artysty.
  ComicDetail: { id: string };
  ComicReader: { comicId: string; chapterId: string; page?: number };
  ComicList: { tag?: string; artist?: string; name: string };
  // autoplay: wejście z ▶ na kafelku (quick-play), SceneDetail sam odpala najlepsze źródło.
  SceneDetail: { id: string; autoplay?: boolean; bestQuality?: boolean };
  Performers: { vertical?: string } | undefined;
  // `seenSince` (ISO timestamp): jeśli ten performer jest favorited, FavoritesScreen
  // przekazuje `last_seen_at` SPRZED markFavoriteSeen. Sceny z `created_at > seenSince`
  // dostają NEW badge.
  PerformerScenes: { id: string; name: string; seenSince?: string; vertical?: string | null };
  // StudioScenes: `id` to studio.slug (do filter scen `studio_slugs`),
  // `studioId` to UUID (do favorite/blacklist API). Backend filtruje scen po slug,
  // ale favorites + blacklist używają UUID.
  StudioScenes: { id: string; name: string; studioId: string; seenSince?: string; vertical?: string | null };
  // StudioMovies: `slug` do filter movies `studio_slugs`, `studioId` (UUID) do favorite.
  StudioMovies: { slug: string; name: string; studioId: string };
  Favorites: undefined;
  WatchLater: undefined;
  // `vertical` przynoszony z zakladki (Anime/JAV). Bez niego lista tagow pokazywala
  // slownictwo GLOWNEGO feedu, wiec z Anime kazdy tag prowadzil donikad.
  Tags: { vertical?: string } | undefined;
  TagScenes: { slug: string; name: string; vertical?: string | null };
  // Strona tworcy klipow (Edge): siatka jego klipow + pelny ekran z pionowym pagerem.
  ClipCreator: { creator: string };
  AppLockSettings: undefined;
  Blacklist: undefined;
  Donate: undefined;
  Supporter: undefined;
  // In-app incognito browser do diagnostyki hostera (long-press na linku playbacku).
  DiagnosticBrowser: { url: string };
  Player: {
    url: string;
    sceneId: string;
    // 'tube:<sitetag>' źródła, telemetria odtwarzania zasilająca ranking źródeł.
    // Opcjonalne; brak → telemetria pomijana (canonical/non-tube).
    origin?: string;
    // Post page URL dla IP-bound tubów (sxyprn/eporner/fpoxxx), re-resolve on error.
    resolvePageUrl?: string;
    // 'movie' = MovieDetail wywołał Player z movieId zamiast sceneId. Backend
    // ma /movies/{id}/progress oddzielnie od /scenes/{id}/progress (2026-05-28).
    // Default 'scene' dla back-compat z istniejącymi nav callami.
    entityKind?: 'scene' | 'movie';
    // playback_source.id, pozwala Playerowi oznaczyć źródło jako dead bez powrotu
    // do SceneDetail (gdy CDN zwróci 404/410 przy odtwarzaniu, sxyprn/fpo „404
    // którego apka nie potrafi zidentyfikować”, bug a78cc3b6). Undefined dla
    // legacy/non-tube nav callów → przycisk „Mark broken” się nie pokazuje.
    playbackId?: string;
    durationSec?: number | null;
    refererHost?: string;
    title?: string;
    mode?: 'video' | 'webview';
    // Lista jakości tego samego wideo (z resolve). Pozwala przełączyć jakość BEZ
    // wychodzenia z playera (user-request 89845707), player robi replace() i wraca
    // na zapamiętaną pozycję. Undefined = brak wyboru (jedno źródło).
    // proxyUrl: proxy tej jakosci, dla Chromecasta, gdy plik wymaga Referera.
    qualityLinks?: { label: string; url: string; headers?: Record<string, string>; proxyUrl?: string }[];
    // Headers do bezpośredniego fetchu CDN URL'a (Referer + User-Agent). Mobile
    // próbuje direct PIERWSZY, bandwidth idzie device→CDN, nie przez VPS proxy.
    // Backend zwraca te headers w StreamLink.headers przy resolve.
    headers?: Record<string, string>;
    // Proxy URL fallback gdy direct fails (CDN IP-bound, np. fpo.xxx z kt_remote_ips).
    // Native player na error → replace na ten URL (proxy re-fetchuje z VPS IP).
    fallbackProxyUrl?: string;
    // Gdy native VideoView dostanie błąd (typowe dla IP-bound CDN URL'i z luluvids/
    // iceyfile/tnmr, extracted z VPS IP, mobile fetch dostaje 403), apka przełącza
    // się automatycznie na WebView z tym URL'em, tam JS embed page sam pobiera
    // m3u8 we własnym kontekście (Cookies + JA3 + IP set ok).
    fallbackEmbedUrl?: string;
    // Skad przyszedl adres (telemetria playback_events.via): 'phone' (resolver na
    // telefonie w SceneDetail), 'backend', 'hoster' (resolver hostera w Playerze),
    // 'webview' (wyciagniety ze strony), 'proxy' (zapasowe proxy), 'movie'.
    via?: string;
    // WebView gra sam w stronie, bez wyciagania adresu do ExoPlayera (patrz lib/pageMode.ts).
    inPage?: boolean;
    // WebView (ten adres albo fallbackEmbedUrl) bez cichego resolvera hostera i bez
    // wyciagania adresu: natywny player dostal adres z tej strony i on wlasnie padl.
    // Bez tego wracalibysmy do tego samego adresu w kolko (przeglad kodu 2.11.2026).
    noExtract?: boolean;
    // Pozostale hostery tej samej strony (supjav: voe, fc2stream, evsishere...), po kolei. WebView
    // przechodzi na nastepny, gdy ten nie laduje sie (blokada sieci), oddaje 404 albo jego
    // resolver nie znajdzie filmu; przy monicie "Source not loading" jest przycisk.
    altEmbedUrls?: string[];
  };
};

const Stack = createNativeStackNavigator<RootStackParamList>();


/**
 * Jeden ekran-gospodarz dla pięciu zakładek. Zakładka to STAN LOKALNY, nie trasa.
 *
 * Poprzednio każda zakładka była osobnym ekranem native stacka, a przełączenie robiło
 * `navigation.replace(t)` — wymieniało cały ekran RAZEM z nagłówkiem, więc pasek zakładek
 * montował się od nowa ze wskaźnikiem już na docelowej pozycji i nie mógł się animować
 * (user widział teleport, zgłoszenie 2026-08-18). Pasek musi przeżywać przełączenie,
 * żeby wskaźnik przejeżdżał, stąd jeden ekran-gospodarz.
 *
 * Odwiedzone zakładki zostają zamontowane (20.11.2026, prośba Jana): wcześniej `key={tab}`
 * montował zakładkę od nowa przy każdym przełączeniu, więc feed Scenes wracał na górę z innymi
 * scenami, a wyszukiwanie w Sites znikało. Teraz jak w pasku zakładek react-navigation:
 * każda zakładka w osobnym `Screen` z react-native-screens, nieaktywne natywnie odpięte
 * (activityState 0), więc się nie rysują, ale trzymają przewinięcie, wyszukiwanie i dane.
 * Każda ma własną instancję (Scenes, JAV i Anime to trzy osobne ScenesScreen), więc tekst
 * wyszukiwania nie przechodzi między sekcjami. Edge montuje się tylko na czas bycia aktywnym,
 * bo trzyma odtwarzacze wideo (pamięć, reference edge OOM).
 */
function HomeScreen({ navigation }: { navigation: { setParams: (p: { tab?: string }) => void } }) {
  const insets = useSafeAreaInsets();
  const [tab, setTab] = React.useState<TopTab>('Scenes');
  const [visited, setVisited] = React.useState<ReadonlySet<TopTab>>(() => new Set<TopTab>(['Scenes']));
  const selectTab = React.useCallback((t: TopTab) => {
    setVisited((v) => (v.has(t) ? v : new Set(v).add(t)));
    setTab(t);
  }, []);
  // Schowane w ustawieniach zakladki znikaja z paska i odmontowuja sie; gdy schowano
  // biezaca, wracamy do Scenes.
  const { hiddenTabs } = usePreferences();
  const tabs = React.useMemo(() => visibleTabs(hiddenTabs), [hiddenTabs]);
  React.useEffect(() => {
    if (!tabs.includes(tab)) setTab('Scenes');
  }, [tabs, tab]);

  // BugReportFAB czyta zakładkę z route.params.tab (nazwa trasy to zawsze 'Scenes').
  React.useEffect(() => {
    navigation.setParams({ tab });
  }, [tab, navigation]);

  // Powrot z ekranu sceny/filmu/performera: pasek ma byc widoczny, nawet jesli lista
  // zostala przewinieta i pasek schowal sie przed wyjsciem (test 2026-09-07).
  useFocusEffect(
    React.useCallback(() => {
      setBarHidden(false);
    }, []),
  );

  return (
    <View style={{ flex: 1, paddingTop: insets.top, backgroundColor: theme.bg }}>
      {/* Gornej belki nie ma (2026-09-07): nazwe sekcji mowi pasek na dole, kolo zebate
          siedzi w wierszu narzedzi, darowizna i zmiana backendu w ustawieniach. Zostaje
          tylko odstep na pasek statusu. */}
      <ScreenContainer enabled hasTwoStates style={{ flex: 1 }}>
        {tabs.filter((t) => t !== 'Edge' && visited.has(t)).map((t) => (
          <Screen key={t} enabled activityState={t === tab ? 2 : 0} style={StyleSheet.absoluteFill}>
            {t === 'Movies' ? (
              <MoviesScreen />
            ) : t === 'Comics' ? (
              <ComicsScreen />
            ) : t === 'Sites' ? (
              <SitesScreen />
            ) : t === 'JAV' ? (
              <ScenesScreen vertical="jav" />
            ) : t === 'Anime' ? (
              <ScenesScreen vertical="animation" />
            ) : (
              <ScenesScreen />
            )}
          </Screen>
        ))}
        {tab === 'Edge' ? (
          <Screen key="Edge" enabled activityState={2} style={StyleSheet.absoluteFill}>
            <SwipeScreen />
          </Screen>
        ) : null}
      </ScreenContainer>
      {/* Zakladki na dole (2026-09-07): pierscien swiatla wokol aktywnej ikony, kciuk
          nie musi siegac gory ekranu. Nazwa sekcji przeszla do naglowka. */}
      {/* key: inny zestaw zakladek = inne pozycje komorek, pasek liczy je od nowa. */}
      <BottomTabsBar key={tabs.join()} tabs={tabs} icons={TAB_ICONS} current={tab} onSelect={selectTab} />
    </View>
  );
}

const TAB_ICONS = {
  Scenes: 'view-grid-outline',
  Edge: 'gesture-swipe-vertical',
  Movies: 'movie-open-outline',
  Comics: 'book-open-page-variant-outline',
  Sites: 'web',
  JAV: 'star-four-points-outline',
  Anime: 'animation-play',
} as const;

const navTheme = {
  ...DefaultTheme,
  dark: true,
  colors: {
    ...DefaultTheme.colors,
    background: theme.bg,
    card: theme.card,
    text: theme.fg,
    border: theme.border,
    primary: theme.accent,
    notification: theme.bad,
  },
};

interface AppNavigatorProps {
  onLogout: () => void;
  client: GoonClient | null;
  appVersion: string;
}

export function AppNavigator({ onLogout, client, appVersion }: AppNavigatorProps) {
  // Ref przypisany do NavigationContainer pozwala BugReportFAB (sibling
  // Stack.Navigator) wyciągnąć current route bez bycia w screen context,
  // useNavigationState wymagałby NavigationContext którego siblings nie mają.
  const navRef = useNavigationContainerRef();
  return (
    <NavigationContainer
      ref={navRef}
      theme={navTheme}
      // Pomiar ladowania ekranow w Sentry (lib/sentryTracing.ts).
      onReady={() => sentryNavigation.registerNavigationContainer(navRef)}
    >
      <View style={{ flex: 1 }}>
        <Stack.Navigator
        screenOptions={{
          // Ekrany podrzedne maja wygladac jak sekcje glowne (2026-09-08): tlo ekranu
          // zamiast jasniejszej belki, bez cienia, tytul tym samym krojem i rozmiarem
          // co naglowki sekcji, strzalka i ikony po prawej w accentText.
          headerStyle: { backgroundColor: theme.bg },
          headerShadowVisible: false,
          headerTitleStyle: { color: theme.fg, fontFamily: fonts.display, fontSize: 17 },
          headerTintColor: theme.accentText,
          contentStyle: { backgroundColor: theme.bg },
          // Przejscie jak w iOS: nowy ekran wjezdza z prawej, poprzedni lekko sie cofa
          // (2026-10-31, porownanie z MyPGallery). Domyslne Androidowe wyplywanie z dolu
          // wygladalo przy przechodzeniu miedzy scenami tanio. Tylko opcja JS, react-native-
          // screens 4.4 w APK ma to natywnie.
          animation: 'ios_from_right',
        }}
      >
        <Stack.Screen name="Scenes" options={{ headerShown: false }}>
          {({ navigation }) => <HomeScreen navigation={navigation} />}
        </Stack.Screen>
        <Stack.Screen
          name="SiteScenes"
          component={SiteScenesScreen}
          options={{ title: 'Site scenes' }}
        />
        <Stack.Screen name="MovieDetail" component={MovieDetailScreen} options={{ title: '' }} />
        <Stack.Screen name="ComicDetail" component={ComicDetailScreen} options={{ title: '' }} />
        <Stack.Screen
          name="ComicReader"
          component={ComicReaderScreen}
          options={{ headerShown: false, animation: 'fade' }}
        />
        <Stack.Screen name="ComicList" component={ComicListScreen} options={{ title: '' }} />
        <Stack.Screen name="SceneDetail" component={SceneDetailScreen} options={{ title: '' }} />
        <Stack.Screen name="Performers" component={PerformersScreen} options={{ title: 'Performers' }} />
        <Stack.Screen name="Favorites" component={FavoritesScreen} options={{ title: 'Favorites' }} />
        <Stack.Screen name="WatchLater" component={WatchLaterScreen} options={{ title: 'Watch later' }} />
        <Stack.Screen
          name="PerformerScenes"
          component={PerformerScenesScreen}
          options={{ title: 'Performer scenes' }}
        />
        <Stack.Screen
          name="StudioScenes"
          component={StudioScenesScreen}
          options={{ title: 'Studio scenes' }}
        />
        <Stack.Screen
          name="StudioMovies"
          component={StudioMoviesScreen}
          options={{ title: 'Studio movies' }}
        />
        <Stack.Screen name="Tags" component={TagsScreen} options={{ title: 'Tags' }} />
        <Stack.Screen
          name="TagScenes"
          component={TagScenesScreen}
          options={{ title: 'Tag scenes' }}
        />
        <Stack.Screen
          name="AppLockSettings"
          options={{ title: 'Settings' }}
        >
          {() => <AppLockSettingsScreen onLogout={onLogout} />}
        </Stack.Screen>
        <Stack.Screen
          name="Blacklist"
          component={BlacklistScreen}
          options={{ title: 'Hidden content' }}
        />
        <Stack.Screen
          name="Donate"
          component={DonateScreen}
          options={{ title: 'Support project' }}
        />
        <Stack.Screen
          name="Supporter"
          component={SupporterScreen}
          options={{ title: 'Supporter' }}
        />
        <Stack.Screen name="ClipCreator" component={ClipCreatorScreen} options={{ title: '' }} />
        <Stack.Screen
          name="DiagnosticBrowser"
          component={DiagnosticBrowserScreen}
          options={{ title: 'Diagnostics (incognito)' }}
        />
        <Stack.Screen
          name="Player"
          component={PlayerScreen}
          options={{
            // Player ma własny custom overlay z back button (controlsTop). Native header
            // dawał ~80-90px czarnego paska w landscape, letterboxowało wideo.
            headerShown: false,
            contentStyle: { backgroundColor: '#000' },
            // Odtwarzacz wchodzi zanikaniem: czarny ekran wideo jadacy z boku wygladal jak blad.
            animation: 'fade',
            // BEZ `orientation`: react-native-screens zamienia 'all' na FULL_SENSOR, ktory
            // ignoruje systemowa blokade obrotu, i wygrywal z naszym unlockAsync
            // (UNSPECIFIED respektuje blokade). Obrotem steruje PlayerScreenActive
            // (zgloszenie 62d0192e: ekran sie obracal mimo wylaczonego autoobrotu).
          }}
        />
        </Stack.Navigator>
        <BugReportFAB client={client} appVersion={appVersion} navRef={navRef} />
      </View>
    </NavigationContainer>
  );
}
