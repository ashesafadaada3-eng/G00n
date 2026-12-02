import * as SecureStore from 'expo-secure-store';

const URL_KEY = 'goon.backend_url';
const API_KEY = 'goon.api_key';
const DEVICE_KEY = 'goon.device_id';

// Stabilne ID instalacji, scope'uje stan usera (favorites/progress/blacklisty) na
// serwerze per urządzenie (bug 2026-06-08: stan był globalny, nowi userzy nadpisywali
// ulubione). Generowane raz, trzymane w SecureStore (przeżywa restart, NIE reinstalację).
let _deviceIdCache: string | null = null;

function _genDeviceId(): string {
  // 32 hex chars, wystarczająco unikalne dla ID instalacji (nie security-critical).
  let s = '';
  for (let i = 0; i < 32; i++) s += Math.floor(Math.random() * 16).toString(16);
  return s;
}

// Przy pierwszym uruchomieniu kilka zapytan prosi o id naraz. Bez wspolnej obietnicy kazde
// generowalo wlasne i zapisywalo je rownolegle, wiec ulubione z pierwszej sesji mogly trafic
// pod id, ktorego po restarcie juz nie bylo (przeglad kodu 2.11.2026).
let _deviceIdPending: Promise<string> | null = null;

export function getDeviceId(): Promise<string> {
  if (_deviceIdCache) return Promise.resolve(_deviceIdCache);
  if (!_deviceIdPending) {
    _deviceIdPending = _loadDeviceId().finally(() => {
      _deviceIdPending = null;
    });
  }
  return _deviceIdPending;
}

/** Nowe id instalacji: wylogowanie z ekranu blokady (zapomniany PIN) nie moze dawac
 *  dostepu do historii i ulubionych poprzedniego id. */
export async function resetDeviceId(): Promise<void> {
  const id = _genDeviceId();
  _deviceIdCache = id;
  try {
    await SecureStore.setItemAsync(DEVICE_KEY, id);
  } catch {
    // zostaje tylko w _deviceIdCache
  }
}

async function _loadDeviceId(): Promise<string> {
  // Keystore potrafi odmowic ("Could not encrypt the value for key 'goon.device_id'",
  // Samsung A7 z Androidem 10, Sentry 2026-09-19). Kazde zapytanie do API czeka na to id,
  // wiec wyjatek stad wylaczal cala apke. Teraz id zostaje w pamieci do konca sesji; bez
  // zapisu po restarcie powstanie nowe, ale apka dziala.
  let id: string | null = null;
  try {
    id = await SecureStore.getItemAsync(DEVICE_KEY);
  } catch {
    id = null;
  }
  if (!id) {
    id = _genDeviceId();
    try {
      await SecureStore.setItemAsync(DEVICE_KEY, id);
    } catch {
      // zostaje tylko w _deviceIdCache
    }
  }
  _deviceIdCache = id;
  return id;
}

// "What's new", ostatnio widziany wpis changelogu. Po dociągnięciu OTA bundle ma
// nowszy changelog → WhatsNewModal pokazuje różnicę i zapisuje najnowszy id.
const CHANGELOG_SEEN_KEY = 'goon.changelog_seen_id';

export async function getLastSeenChangelog(): Promise<string | null> {
  return SecureStore.getItemAsync(CHANGELOG_SEEN_KEY);
}

export async function setLastSeenChangelog(id: string): Promise<void> {
  await SecureStore.setItemAsync(CHANGELOG_SEEN_KEY, id);
}

// Ankieta in-app: flaga "odpowiedziane albo pominiete" per ankieta (SurveyModal).
// Klucz z id ankiety, wiec kolejna ankieta (nowy id) sama zapyta od nowa.
const SURVEY_DONE_PREFIX = 'goon.survey_done.';

export async function getSurveyDone(surveyId: string): Promise<boolean> {
  try {
    return (await SecureStore.getItemAsync(SURVEY_DONE_PREFIX + surveyId)) === '1';
  } catch {
    return true; // brak SecureStore: nie meczyc ankieta w kolko
  }
}

export async function setSurveyDone(surveyId: string): Promise<void> {
  await SecureStore.setItemAsync(SURVEY_DONE_PREFIX + surveyId, '1');
}

// "Pierwsze uruchomienie za nami". Dawniej flaga slajdow samouczka; od 2026-11-02 slajdow
// nie ma (podpowiedzi w lib/tips.tsx), a flage ustawia TipsProvider przy pierwszym starcie.
// Dalej z niej korzystaja "What's new" i ankieta: nowy user nie dostaje ich na dzien dobry.
const ONBOARDING_SEEN_KEY = 'goon.onboarding_seen_v1';

export async function getOnboardingSeen(): Promise<boolean> {
  try {
    return (await SecureStore.getItemAsync(ONBOARDING_SEEN_KEY)) === '1';
  } catch {
    return true; // brak SecureStore → nie blokuj UI tutorialem w kółko
  }
}

export async function setOnboardingSeen(seen: boolean): Promise<void> {
  try {
    if (seen) await SecureStore.setItemAsync(ONBOARDING_SEEN_KEY, '1');
    else await SecureStore.deleteItemAsync(ONBOARDING_SEEN_KEY);
  } catch {
    // ignore, keychain quirks
  }
}

// Podpowiedzi przy pierwszym uzyciu (lib/tips.tsx): lista juz pokazanych. null = nie da sie
// odczytac (keystore), wtedy podpowiedzi wcale, zamiast tych samych przy kazdym starcie.
const TIPS_SEEN_KEY = 'goon.tips_seen';

export async function getTipsSeen(): Promise<string[] | null> {
  try {
    const v = JSON.parse((await SecureStore.getItemAsync(TIPS_SEEN_KEY)) || '[]');
    return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : [];
  } catch {
    return null;
  }
}

export async function setTipsSeen(ids: string[]): Promise<void> {
  try {
    await SecureStore.setItemAsync(TIPS_SEEN_KEY, JSON.stringify(ids));
  } catch {
    // ignore, keychain quirks
  }
}

// Liczba kolumn w siatkach scen (1/2/3). Feedback mobilism: domyślne 2 kol = za małe
// miniaturki na telefonie do rozpoznania performera. Default 2 (tablet-friendly).
const GRID_COLS_KEY = 'goon.grid_columns';

export async function getGridColumns(): Promise<number> {
  const v = await SecureStore.getItemAsync(GRID_COLS_KEY);
  const n = v ? parseInt(v, 10) : 2;
  return n === 1 || n === 2 || n === 3 ? n : 2;
}

export async function setGridColumns(n: number): Promise<void> {
  await SecureStore.setItemAsync(GRID_COLS_KEY, String(n));
}

// Domyślna jakość odtwarzania (user-request: mniej klików). Gdy resolve zwróci kilka
// jakości i jest dopasowanie do tej wartości, apka pomija picker i gra od razu. 'auto'
// = zawsze pokaż picker (stare zachowanie). 'lowest' = najniższa dostępna.
export type DefaultQuality = 'auto' | 2160 | 1080 | 720 | 480 | 'lowest';
const DEFAULT_QUALITY_KEY = 'goon.default_quality';

export async function getDefaultQuality(): Promise<DefaultQuality> {
  const v = await SecureStore.getItemAsync(DEFAULT_QUALITY_KEY);
  if (!v) return 'auto';
  if (v === 'auto' || v === 'lowest') return v;
  const n = parseInt(v, 10);
  return n === 2160 || n === 1080 || n === 720 || n === 480 ? (n as DefaultQuality) : 'auto';
}

export async function setDefaultQuality(v: DefaultQuality): Promise<void> {
  await SecureStore.setItemAsync(DEFAULT_QUALITY_KEY, String(v));
}

// Auto-obrót w playerze. Player domyślnie odblokowuje orientację (unlockAsync), żeby
// dało się oglądać poziomo, ale wtedy telefon położony płasko na stole sam skacze
// między orientacjami (bug-report 55da1c3f: "I can't turn off auto rotate. Which is a
// problem when I put the phone on a flat surface"). Off = player zostaje w pionie,
// a przełącznik pełnego ekranu dalej pozwala wejść w poziom RĘCZNIE.
// Default true = dotychczasowe zachowanie.
const AUTO_ROTATE_KEY = 'goon.player_auto_rotate';

export async function getAutoRotate(): Promise<boolean> {
  const v = await SecureStore.getItemAsync(AUTO_ROTATE_KEY);
  return v === null ? true : v === '1';
}

export async function setAutoRotate(on: boolean): Promise<void> {
  await SecureStore.setItemAsync(AUTO_ROTATE_KEY, on ? '1' : '0');
}

// Odtwarzacz (2026-10-31): krok podwojnego tapniecia, dopasowanie obrazu, nastepny film.
export const DOUBLE_TAP_OPTIONS = [5, 10, 15, 30] as const;
const DOUBLE_TAP_KEY = 'goon.player_double_tap_sec';

export async function getDoubleTapSeekSec(): Promise<number> {
  const v = Number(await SecureStore.getItemAsync(DOUBLE_TAP_KEY));
  return (DOUBLE_TAP_OPTIONS as readonly number[]).includes(v) ? v : 15;
}

export async function setDoubleTapSeekSec(sec: number): Promise<void> {
  await SecureStore.setItemAsync(DOUBLE_TAP_KEY, String(sec));
}

export type VideoFit = 'contain' | 'cover' | 'fill';
const VIDEO_FIT_KEY = 'goon.player_video_fit';

export async function getVideoFit(): Promise<VideoFit> {
  const v = await SecureStore.getItemAsync(VIDEO_FIT_KEY);
  return v === 'cover' || v === 'fill' ? v : 'contain';
}

export async function setVideoFit(fit: VideoFit): Promise<void> {
  await SecureStore.setItemAsync(VIDEO_FIT_KEY, fit);
}

const AUTOPLAY_NEXT_KEY = 'goon.player_autoplay_next';

export async function getAutoplayNext(): Promise<boolean> {
  const v = await SecureStore.getItemAsync(AUTOPLAY_NEXT_KEY);
  return v === null ? true : v === '1';
}

export async function setAutoplayNext(on: boolean): Promise<void> {
  await SecureStore.setItemAsync(AUTOPLAY_NEXT_KEY, on ? '1' : '0');
}

// Bufor wideo w glownym odtwarzaczu (2026-11-02, wzor z MyPGallery). Wiekszy bufor = skok do
// przodu w obrebie pobranego kawalka bez czekania. 'standard' = domyslne expo-video (25 s).
// Opcje dla ExoPlayera: videoBufferOptions w screens/player/common.ts. Domyslnie Standard
// (od 2.11 wieczorem, wczesniej More): w expo-video 2.0.6 More ma prog wznowienia po zacieciu
// 25 ms, wiec na slabym laczu tnie sie co chwile. More znowu domyslnie po latce przy APK.
export type VideoBuffer = 'standard' | 'more' | 'max';
const VIDEO_BUFFER_KEY = 'goon.player_video_buffer';

export async function getVideoBuffer(): Promise<VideoBuffer> {
  const v = await SecureStore.getItemAsync(VIDEO_BUFFER_KEY);
  return v === 'more' || v === 'max' ? v : 'standard';
}

export async function setVideoBuffer(b: VideoBuffer): Promise<void> {
  await SecureStore.setItemAsync(VIDEO_BUFFER_KEY, b);
}

// Stukniecie kafelka od razu odtwarza (2026-11-02, wzor z MyPGallery "Video Detail Screen"):
// ekran sceny podmienia sie na odtwarzacz, wstecz wraca na liste. Domyslnie wylaczone.
const TAP_TO_PLAY_KEY = 'goon.tile_tap_plays';

export async function getTapToPlay(): Promise<boolean> {
  return (await SecureStore.getItemAsync(TAP_TO_PLAY_KEY)) === '1';
}

export async function setTapToPlay(on: boolean): Promise<void> {
  await SecureStore.setItemAsync(TAP_TO_PLAY_KEY, on ? '1' : '0');
}

// Schowane zakladki dolnego paska (27.11.2026), lista nazw z lib/tabs.ts.
const HIDDEN_TABS_KEY = 'goon.hidden_tabs';

export async function getHiddenTabs(): Promise<string[]> {
  try {
    const v = JSON.parse((await SecureStore.getItemAsync(HIDDEN_TABS_KEY)) ?? '[]');
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

export async function setHiddenTabs(tabs: string[]): Promise<void> {
  await SecureStore.setItemAsync(HIDDEN_TABS_KEY, JSON.stringify(tabs));
}

// Wyglad kafelka sceny (2026-11-02, wzor z MyPGallery): rogi, gdzie tytul, co widac na
// miniaturze. Kolumny zostaja osobno (goon.grid_columns). Ustawia TileLayoutSheet.
export type TileTitle = 'below' | 'over' | 'off';
export interface TileStyle {
  radius: number;
  title: TileTitle;
  duration: boolean;
  quality: boolean;
  site: boolean;
  playButton: boolean;
}
export const TILE_RADII = [0, 6, 14] as const;
export const DEFAULT_TILE_STYLE: TileStyle = {
  radius: 6,
  title: 'below',
  duration: true,
  quality: true,
  site: true,
  playButton: true,
};
const TILE_STYLE_KEY = 'goon.tile_style';

export async function getTileStyle(): Promise<TileStyle> {
  const raw = await SecureStore.getItemAsync(TILE_STYLE_KEY);
  if (!raw) return DEFAULT_TILE_STYLE;
  try {
    const v = JSON.parse(raw) as Partial<TileStyle>;
    const flag = (x: unknown, d: boolean) => (typeof x === 'boolean' ? x : d);
    const d = DEFAULT_TILE_STYLE;
    return {
      radius: (TILE_RADII as readonly number[]).includes(v.radius as number) ? (v.radius as number) : d.radius,
      title: v.title === 'over' || v.title === 'off' ? v.title : 'below',
      duration: flag(v.duration, d.duration),
      quality: flag(v.quality, d.quality),
      site: flag(v.site, d.site),
      playButton: flag(v.playButton, d.playButton),
    };
  } catch {
    return DEFAULT_TILE_STYLE;
  }
}

export async function setTileStyle(s: TileStyle): Promise<void> {
  await SecureStore.setItemAsync(TILE_STYLE_KEY, JSON.stringify(s));
}

export interface Credentials {
  baseUrl: string;
  apiKey: string;
}

export async function loadCredentials(): Promise<Credentials | null> {
  const baseUrl = await SecureStore.getItemAsync(URL_KEY);
  const apiKey = await SecureStore.getItemAsync(API_KEY);
  if (!baseUrl || !apiKey) return null;
  return { baseUrl, apiKey };
}

export async function saveCredentials(c: Credentials): Promise<void> {
  await SecureStore.setItemAsync(URL_KEY, c.baseUrl);
  await SecureStore.setItemAsync(API_KEY, c.apiKey);
}

export async function clearCredentials(): Promise<void> {
  await SecureStore.deleteItemAsync(URL_KEY);
  await SecureStore.deleteItemAsync(API_KEY);
}
