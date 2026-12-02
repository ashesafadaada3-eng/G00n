// MUST be the first import for react-navigation 7 + reanimated/gesture-handler
// in release builds. Otherwise Hermes-bundled APK boots to a white screen.
import 'react-native-gesture-handler';
// Guard na Alert.alert (AppState==='active'), kill crasha "Adding window failed" /
// DeadObjectException gdy dialog leci na martwym oknie (Sentry ddec9d6b). Side-effect.
import './src/lib/alertGuard';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as Sentry from '@sentry/react-native';
import Constants from 'expo-constants';
import { registerRootComponent } from 'expo';
import { useFonts } from 'expo-font';
import { Text as RNText } from 'react-native';
import * as ScreenCapture from 'expo-screen-capture';
import { StatusBar } from 'expo-status-bar';
import * as Updates from 'expo-updates';
import {
  apkInstallerAvailable,
  canRequestInstall,
  installApk,
  openInstallPermissionSettings,
} from './src/native/apkInstaller';
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, AppState, AppStateStatus, Linking, View } from 'react-native';
import { GestureHandlerRootView } from 'react-native-gesture-handler';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { GoonClient } from './src/api';
import { ClientProvider } from './src/ClientContext';
import { PreferencesProvider } from './src/PreferencesContext';
import { MovieActionsProvider } from './src/MovieActionsContext';
import { SceneActionsProvider } from './src/SceneActionsContext';
import { SurveyModal } from './src/components/SurveyModal';
import { TipsProvider } from './src/lib/tips';
import { WhatsNewModal } from './src/components/WhatsNewModal';
import { ErrorBoundary } from './src/ErrorBoundary';
import { isAccepted as isAgeGateAccepted } from './src/lib/agegate';
import { APP_VERSION, NATIVE_RUNTIME, isNewerVersion, nativeBuildNumber } from './src/lib/appVersion';
import { DEFAULT_API_KEY, DEFAULT_BACKEND_URL } from './src/lib/backend';
import { clearPin, getSettings as getLockSettings, setEnabled as setLockEnabled } from './src/lib/applock';
import { PageHtmlFetcherHost } from './src/lib/pageHtml';
import { scrubTransaction, sentryTracingOptions } from './src/lib/sentryTracing';
import { initOrientation } from './src/lib/tablet';
import { AppNavigator } from './src/navigation';
import { AgeGateScreen } from './src/screens/AgeGateScreen';
import { AppLockScreen } from './src/screens/AppLockScreen';
import { LoginScreen } from './src/screens/LoginScreen';
import { clearCredentials, loadCredentials, resetDeviceId } from './src/storage';
import { theme } from './src/theme';

// Sentry: init przed registerRootComponent. Pusty DSN → SDK no-op (devel build bez
// crash reportingu). DSN czytamy z `EXPO_PUBLIC_SENTRY_DSN` (Expo SDK 49+ auto-injectuje
// env var do bundla przy buildzie), z fallback na app.json `extra.sentryDsn` (legacy).
// Lokalnie: ustaw w `mobile/.env` (gitignored). CI: GitHub Secret `SENTRY_DSN` →
// workflow exportuje jako `EXPO_PUBLIC_SENTRY_DSN` przed gradle build.
const SENTRY_DSN =
  process.env.EXPO_PUBLIC_SENTRY_DSN ||
  (Constants.expoConfig?.extra?.sentryDsn as string | undefined);
const SENTRY_ENV =
  process.env.EXPO_PUBLIC_SENTRY_ENVIRONMENT ||
  (Constants.expoConfig?.extra?.sentryEnvironment as string | undefined) ||
  'production';
/**
 * Którą paczkę JS realnie odpalił użytkownik. Bez tego KAŻDY crash jest nie do
 * zinterpretowania: `release` bierze się z `app.json` i przy publikacji OTA się NIE
 * zmienia, więc raport sprzed poprawki wygląda identycznie jak raport po niej.
 * Przy GOON-1S (crash na `maintainVisibleContentPosition`) nie dało się rozstrzygnąć,
 * czy poprawka nie działa, czy to ogon starych instalacji.
 */
function otaTags(): Record<string, string> {
  try {
    return {
      ota_update: Updates.isEmbeddedLaunch ? 'embedded' : Updates.updateId ?? 'unknown',
      ota_created: Updates.createdAt?.toISOString() ?? 'embedded',
      ota_runtime: Updates.runtimeVersion ?? 'unknown',
      // Awaryjny start = paczka OTA nie dała się załadować i apka cofnęła się do tej
      // wbudowanej w APK. Inaczej wygląda to jak zwykły start na starym kodzie.
      ota_emergency: Updates.isEmergencyLaunch ? 'yes' : 'no',
    };
  } catch {
    return { ota_update: 'unavailable' };
  }
}

if (SENTRY_DSN) {
  Sentry.init({
    initialScope: { tags: otaTags() },
    dsn: SENTRY_DSN,
    environment: SENTRY_ENV,
    // 0.1 = 10% sesji z pomiarem czasu ekranow i zapytan do API (src/lib/sentryTracing.ts).
    // Errory są zawsze 100%.
    tracesSampleRate: 0.1,
    ...sentryTracingOptions,
    beforeSendTransaction: (event) => scrubTransaction(event),
    // Lokalna wersja appki, dystyngwuje builds w Sentry release filter. expo-constants
    // czyta `version` z `app.json` (a nie z package.json), więc tutaj `expoConfig.version`.
    release: `goon-mobile@${Constants.expoConfig?.version ?? '0.0.0'}`,
    // Filtr szumu: Android Background ANR (łapany przez AppExitInfo) to OS zamrażający
    // apkę w TLE i raportujący "nie odpowiada", zero ramek JS/app, nic do naprawy
    // (GOON-1D). Dropujemy TYLKO background; foreground ANR zostaje (realny jank).
    beforeSend: (event) => {
      const isAnr = event.exception?.values?.some(
        (v) => v?.type === 'ApplicationNotResponding' || /\bANR\b/.test(v?.value || ''),
      );
      if (isAnr && event.contexts?.app?.in_foreground === false) return null;
      return event;
    },
    // Okruszki XHR/fetch niosly adresy stron tubow (tytuly w slugach) i manifestow, czyli
    // historie ogladania, przy kazdym bledzie (przeglad kodu 2.11.2026). Zostaje sam host
    // i metoda; dla naszego API sciezka bez zapytania (same identyfikatory).
    beforeBreadcrumb: (crumb) => {
      if ((crumb.category === 'xhr' || crumb.category === 'fetch') && crumb.data?.url) {
        try {
          const u = new URL(String(crumb.data.url));
          const ours = u.hostname.endsWith('goon-foss.org');
          crumb.data = {
            ...crumb.data,
            url: ours ? `${u.protocol}//${u.hostname}${u.pathname}` : u.hostname,
          };
        } catch {
          crumb.data = { ...crumb.data, url: '[url]' };
        }
      }
      return crumb;
    },
    // sendDefaultPii=false (default), IP / user-agent / cookies nie idą do Sentry.
    // attachScreenshot=false, scena thumbnails / video frames nie wyciekną w error reports.
  });
  // Boot breadcrumb (NIE event). Wcześniej `captureMessage('mobile boot OK', level:info)`
  // tworzył osobny event przy KAŻDYM starcie → 171 eventów / 13 userów szumu w dashboardzie
  // (GOON-Q). Diagnostyk spełnił rolę, wiemy że SDK wysyła. Breadcrumb zostawia kontekst
  // bootu doczepiony do realnych błędów, ale nie zaśmieca listy issue.
  Sentry.addBreadcrumb({
    category: 'boot',
    message: 'mobile boot OK',
    level: 'info',
  });
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 30_000 },
  },
});

// Globalny default fontu dla całego <Text>, General Sans Regular jako body.
// Komponenty które chcą display/mono nadpisują fontFamily jawnie (bo RN nie
// syntezuje weightów dla custom fontów). Bold-ale-bez-fontFamily tekst zostanie
// Regular weightem General Sans, wciąż distinctive face, akceptowalne dla
// nietkniętych ekranów; high-traffic komponenty mają jawny Semibold.
let _textDefaultApplied = false;
function applyDefaultFont() {
  if (_textDefaultApplied) return;
  _textDefaultApplied = true;
  const T = RNText as unknown as { defaultProps?: { style?: unknown } };
  T.defaultProps = T.defaultProps || {};
  const prev = T.defaultProps.style;
  T.defaultProps.style = [{ fontFamily: 'GeneralSans-Regular' }, prev].filter(Boolean);
}

export default function App() {
  const [fontsLoaded, fontsError] = useFonts({
    'GeneralSans-Regular': require('./assets/fonts/GeneralSans-Regular.ttf'),
    'GeneralSans-Medium': require('./assets/fonts/GeneralSans-Medium.ttf'),
    'GeneralSans-Semibold': require('./assets/fonts/GeneralSans-Semibold.ttf'),
    'GeistMono-Regular': require('./assets/fonts/GeistMono-Regular.ttf'),
  });
  // Fail-open: błąd ładowania fontów NIE MOŻE wieszać bootu. `fontsLoaded` zostaje
  // false na zawsze przy odrzuconym loadAsync (np. rozjazd JS/natywki w dev build,
  // 2026-08-18: 'AppDirectories not found' → wieczny spinner). System font < brak apki.
  const fontsSettled = fontsLoaded || fontsError != null;
  if (fontsLoaded) applyDefaultFont();

  const [hydrated, setHydrated] = useState(false);
  const [ageAccepted, setAgeAccepted] = useState(false);
  const [client, setClient] = useState<GoonClient | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [locked, setLocked] = useState(false);
  // Pobieranie APK trwa i nic nie bylo tego widac: user klikal Install, a przez minute
  // (87 MB) nie dzialo sie NIC, wiec zglaszal, ze przycisk nie dziala (zgloszenie z apki
  // 2026-09-16). Ten stan rysuje nakladke z kreceleem na czas pobierania.
  const [installing, setInstalling] = useState(false);
  const backgroundedAt = useRef<number | null>(null);
  // Ostatni udany odczyt: blokada wlaczona. Przy bledzie Keystore zamykamy tylko wtedy.
  const lockKnownOnRef = useRef(false);

  // Tablet: obrot odblokowany od startu, zanim cokolwiek zagra; telewizor: odczyt blokady
  // aktywnosci (opis w src/lib/tablet.ts).
  useEffect(() => {
    initOrientation();
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const accepted = await isAgeGateAccepted();
        setAgeAccepted(accepted);
        const creds = await loadCredentials();
        if (creds) {
          setClient(new GoonClient(creds.baseUrl, creds.apiKey));
        } else {
          // No stored credentials → auto-connect to the public instance.
          // LoginScreen only appears after an explicit "Sign out".
          setClient(new GoonClient(DEFAULT_BACKEND_URL, DEFAULT_API_KEY));
        }
        const lockSettings = await getLockSettings();
        lockKnownOnRef.current = lockSettings.enabled && lockSettings.hasPin;
        if (lockKnownOnRef.current) {
          setLocked(true);
        }
      } catch (e) {
        // SecureStore may fail on devices without lockscreen / keychain quirks,
        // surface the error instead of silently white-screening.
        setBootError(e instanceof Error ? e.message : String(e));
      } finally {
        setHydrated(true);
      }
    })();
  }, []);

  // FLAG_SECURE, blocks screenshots and hides app preview from app switcher.
  // WŁĄCZONE 2026-06-16: realni userzy (mobilism), NSFW treść nie ma wyciekać do
  // Recents/screenshotów (user feedback). Gate na !__DEV__: RELEASE (userzy, też po OTA)
  // ma ochronę, DEBUG (expo run:android na emulatorze) jej NIE ma → adb screencap działa
  // do wizualnego debugu. Bezpieczne do publikacji (release nadal secure).
  const SCREEN_CAPTURE_PROTECTION = !__DEV__;
  useEffect(() => {
    if (!SCREEN_CAPTURE_PROTECTION) return;
    ScreenCapture.preventScreenCaptureAsync('goon-applock').catch(() => {});
    return () => {
      ScreenCapture.allowScreenCaptureAsync('goon-applock').catch(() => {});
    };
  }, []);

  // Update flow, DWUSTOPNIOWY:
  //   B) Expo Updates (silent JS bundle): jeśli backend ma nowszy bundle
  //      manifest dla naszego runtimeVersion, pobieramy go w tle bez dialogu i wchodzi
  //      przy następnym uruchomieniu. Bez reloadAsync (2026-10-21): przeładowanie
  //      1-3 s po starcie, przy zamontowanym interfejsie, potrafiło wywalić apkę
  //      natywnie (GOON-9C, na emulatorze 1 na 41 przeładowań).
  //      Większość naszych zmian (api.ts, screens, components) to JS, silent.
  //   A) APK install (PackageInstaller native): jeśli backend `/version` ma
  //      wersję ZNACZNIE wyższą niż embedded (native bump z nowym Kotlin/manifest),
  //      pokaż dialog → native installer (1-click "Install update?").
  // Fallback: gdy expo-updates SDK niedostępne (dev build, web), używamy starego
  // flow z Linking.openURL.
  const updateChecked = useRef(false);
  useEffect(() => {
    if (!client || updateChecked.current) return;
    updateChecked.current = true;
    (async () => {
      // Etap B: silent JS update, tylko pobranie (wchodzi przy następnym starcie)
      if (Updates.isEnabled) {
        try {
          const upd = await Updates.checkForUpdateAsync();
          if (upd.isAvailable) await Updates.fetchUpdateAsync();
        } catch {
          // OTA fail (brak sieci / 204 / TLS pin mismatch), leciemy do A.
        }
      }
      // Etap A: APK update prompt (native bump albo Expo Updates disabled)
      try {
        const out = await client.getServerVersion();
        // Kolejność źródeł: numer builda APK → runtime → numer wersji. `APP_VERSION` bierze
        // się z app.json, które przyjeżdża razem z paczką OTA, więc stary APK po
        // aktualizacji raportuje nową wersję i sam siebie uznaje za aktualny. Runtime
        // jest z natywnego manifestu, ale zmienia się tylko przy zmianie kanału OTA:
        // 0.4.0 i 0.4.1 mają ten sam runtime 1.4, więc wydanie naprawcze nie docierało
        // do nikogo (crash expo-video z 0.4.0 wracał do Sentry dzień po poprawce).
        // Numer builda rozróżnia nawet dwa APK na tym samym kanale.
        const nativeBuild = await nativeBuildNumber();
        const serverBuild = typeof out.apk_build === 'number' ? out.apk_build : null;
        const needsApk = serverBuild && nativeBuild
          ? serverBuild > nativeBuild
          : out.runtime_version && NATIVE_RUNTIME
            ? isNewerVersion(out.runtime_version, NATIVE_RUNTIME)
            : isNewerVersion(out.version, APP_VERSION);
        if (out.version && needsApk && out.apk_url) {
          // In-app installer dostępny → "Install" zamiast "Download"
          if (apkInstallerAvailable) {
            const pendingApkUrl = out.apk_url!;
            const runInstall = async () => {
              setInstalling(true);
              try {
                await installApk(pendingApkUrl);
                // PackageInstaller pokazuje natywny dialog, JS już nie ma co robić.
              } catch (e) {
                // Gdy pobieranie albo instalacja padnie, zostaje przegladarka: plik jest
                // pod tym samym adresem (na repo git APK nie ma, pyta o to user).
                Alert.alert(
                  'Install failed',
                  `${e instanceof Error ? e.message : String(e)}\n\nYou can download the APK in your browser instead.`,
                  [
                    { text: 'Later', style: 'cancel' },
                    { text: 'Download', onPress: () => Linking.openURL(pendingApkUrl).catch(() => {}) },
                  ],
                );
              } finally {
                setInstalling(false);
              }
            };
            const tryInstall = async () => {
              const granted = await canRequestInstall();
              if (granted) {
                await runInstall();
                return;
              }
              // Brak permission → wystaw Settings + zarejestruj AppState listener
              // który po powrocie do appki (granted=true) automatycznie odpali
              // installApk. Bez tego user musi zamknąć i otworzyć dialog Update
              // jeszcze raz po toggling permission, zgłaszane w bug-report 97adff93.
              const sub = AppState.addEventListener('change', async (next) => {
                if (next !== 'active') return;
                const now = await canRequestInstall();
                if (now) {
                  sub.remove();
                  await runInstall();
                }
              });
              // Safety timeout: zdejmij listener po 5 minutach jeśli user nie
              // grantnął (uniknie wycieku w przypadku Settings-canceled).
              setTimeout(() => sub.remove(), 5 * 60 * 1000);
              Alert.alert(
                'Install permission',
                'Allow installing updates from Goon? Toggle "Allow from this source", then tap back and the install starts automatically.',
                [
                  { text: 'Cancel', style: 'cancel', onPress: () => sub.remove() },
                  { text: 'Open Settings', onPress: () => openInstallPermissionSettings() },
                ],
              );
            };
            Alert.alert(
              'Update available',
              // NIE pokazujemy tu numeru wersji aplikacji. Po aktualizacji OTA bierze się
              // on z manifestu paczki, a nie z zainstalowanego APK, więc na starym APK
              // wyświetlały się dwie identyczne liczby („Server: 0.3.0, App: 0.3.0") i
              // monit wyglądał na pomyłkę.
              `Goon ${out.version} is ready. It adds parts that silent updates cannot deliver, so it installs like a normal app.\n\nInstall now?`,
              // Trzy przyciski to maksimum androidowego dialogu. „Download" zostaje,
              // bo instalator w apce potrafi nie wystartowac (brak zgody, padniete
              // pobieranie), a wtedy user nie ma jak wziac pliku recznie.
              [
                { text: 'Later', style: 'cancel' },
                { text: 'Download', onPress: () => Linking.openURL(out.apk_url!).catch(() => {}) },
                { text: 'Install', onPress: tryInstall },
              ],
            );
          } else {
            // Fallback: Chrome download
            Alert.alert(
              'Update available',
              `Goon ${out.version} is ready. It adds parts that silent updates cannot deliver, so you install it yourself.\n\nTap "Download" to get the APK.`,
              [
                { text: 'Later', style: 'cancel' },
                {
                  text: 'Download',
                  onPress: () => Linking.openURL(out.apk_url!).catch(() => {}),
                },
              ],
            );
          }
        }
      } catch {
        // best-effort
      }
    })();
  }, [client]);

  // AppState lock-on-background, re-lock if user backgrounded longer than timeout.
  useEffect(() => {
    const sub = AppState.addEventListener('change', async (next: AppStateStatus) => {
      if (next === 'background' || next === 'inactive') {
        backgroundedAt.current = Date.now();
        return;
      }
      if (next === 'active') {
        const at = backgroundedAt.current;
        backgroundedAt.current = null;
        if (at === null) return;
        let settings;
        try {
          settings = await getLockSettings();
        } catch {
          // Keystore odmowil odczytu: gdy blokada byla wlaczona, zamykamy zamiast
          // przepuszczac (wczesniej odrzucona obietnica = apka zostawala otwarta).
          if (lockKnownOnRef.current) setLocked(true);
          return;
        }
        lockKnownOnRef.current = settings.enabled && settings.hasPin;
        if (!(settings.enabled && settings.hasPin)) return;
        const elapsed = Math.floor((Date.now() - at) / 1000);
        if (elapsed >= settings.timeoutSeconds) {
          setLocked(true);
        }
      }
    });
    return () => sub.remove();
  }, []);

  if (!fontsSettled || !hydrated) {
    return (
      <View style={{ flex: 1, backgroundColor: theme.bg, justifyContent: 'center' }}>
        <ActivityIndicator color={theme.fg} />
      </View>
    );
  }

  // Age gate takes precedence over everything else, must be accepted at the
  // current ToS version before any UI (lock, login, browse) is reachable.
  if (!ageAccepted) {
    return (
      <GestureHandlerRootView style={{ flex: 1 }}>
        <SafeAreaProvider>
          <StatusBar style="light" />
          <AgeGateScreen onAccept={() => setAgeAccepted(true)} />
        </SafeAreaProvider>
      </GestureHandlerRootView>
    );
  }

  // App lock takes precedence over everything (even login). Refresh settings every
  // unlock so a freshly-disabled lock doesn't bounce back next background.
  if (locked) {
    return (
      <GestureHandlerRootView style={{ flex: 1 }}>
        <SafeAreaProvider>
          <StatusBar style="light" />
          <AppLockScreen
            onUnlock={() => setLocked(false)}
            onLogout={async () => {
              // Wylogowanie z blokady to droga "zapomnialem PIN-u": po ponownym polaczeniu
              // ten sam device id dawal cala historie i ulubione bez PIN-u (przeglad kodu
              // 2.11.2026). Nowe id i wylaczona blokada; stare dane wraca tylko kod
              // synchronizacji.
              await clearCredentials();
              await resetDeviceId();
              await clearPin().catch(() => {});
              await setLockEnabled(false).catch(() => {});
              setClient(null);
              queryClient.clear();
              setLocked(false);
            }}
          />
        </SafeAreaProvider>
      </GestureHandlerRootView>
    );
  }

  return (
    <ErrorBoundary>
      <GestureHandlerRootView style={{ flex: 1 }}>
        <SafeAreaProvider>
          <QueryClientProvider client={queryClient}>
            <StatusBar style="light" />
            {bootError ? (
              <View style={{ flex: 1, backgroundColor: theme.bg, padding: 20 }}>
                <View style={{ marginTop: 80 }}>
                  <ActivityIndicator color={theme.bad} />
                </View>
              </View>
            ) : null}
            {installing ? (
              <View
                style={{
                  position: 'absolute',
                  left: 0,
                  right: 0,
                  top: 0,
                  bottom: 0,
                  zIndex: 100,
                  backgroundColor: 'rgba(0,0,0,0.75)',
                  alignItems: 'center',
                  justifyContent: 'center',
                  padding: 32,
                }}
              >
                <ActivityIndicator color={theme.fg} size="large" />
                <RNText style={{ color: theme.fg, marginTop: 16, fontSize: 15, textAlign: 'center' }}>
                  Downloading the update
                </RNText>
                <RNText style={{ color: theme.muted, marginTop: 8, fontSize: 13, textAlign: 'center', lineHeight: 19 }}>
                  About 87 MB. Android will ask you to confirm the install when it finishes.
                </RNText>
              </View>
            ) : null}
            {client ? (
              <ClientProvider client={client}>
                <PreferencesProvider>
                  <SceneActionsProvider>
                    <MovieActionsProvider>
                      {/* Podpowiedzi przy pierwszym uzyciu (lib/tips.tsx), zamiast slajdow. */}
                      <TipsProvider>
                        <AppNavigator
                          client={client}
                          appVersion={APP_VERSION}
                          onLogout={async () => {
                            await clearCredentials();
                            setClient(null);
                            queryClient.clear();
                          }}
                        />
                      </TipsProvider>
                      <WhatsNewModal />
                      <PageHtmlFetcherHost />
                      <SurveyModal />
                    </MovieActionsProvider>
                  </SceneActionsProvider>
                </PreferencesProvider>
              </ClientProvider>
            ) : (
              <LoginScreen
                onAuthenticated={(baseUrl, apiKey) => setClient(new GoonClient(baseUrl, apiKey))}
              />
            )}
          </QueryClientProvider>
        </SafeAreaProvider>
      </GestureHandlerRootView>
    </ErrorBoundary>
  );
}

// `package.json:main` points to this file directly, so we must register the
// root component ourselves (the standard `expo/AppEntry` boilerplate is bypassed).
// Without this line release builds load the bundle but throw
// `Invariant Violation: "main" has not been registered` and white-screen.
//
// Sentry.wrap() owija App w error boundary + adds touch event tracking, standardowy
// pattern z docs Sentry RN. No-op gdy DSN pusty.
registerRootComponent(SENTRY_DSN ? Sentry.wrap(App) : App);
