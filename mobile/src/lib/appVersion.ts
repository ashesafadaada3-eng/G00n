import Constants from 'expo-constants';
import * as Updates from 'expo-updates';
import { Platform } from 'react-native';

/**
 * Aktualna wersja appki, używana do display'u (BugReportFAB, Update dialog)
 * i porównań z `/version` z serwera.
 *
 * Źródła w kolejności preferencji:
 *  1. `Constants.expoConfig?.version`, działa gdy OTA manifest ma `extra.expoClient`
 *     (publish_update.py embeduje tam app.json). W release APK przed pierwszym OTA
 *     bierze się to z app.json bundled w build.
 *  2. Hardcoded fallback, chroni przed OTA-z-pustego-extra (bug 2026-05-12, gdzie
 *     stara wersja publish_update.py wysyłała `extra: {}` → expoConfig=null po
 *     reload-zie → version='0.0.0' → fałszywy "Update available" dialog).
 *
 * **Bump przy każdym APK release** żeby APK fallback pasował do realnej wersji.
 * OTA-only releases (silent JS update) NIE bumpują tego, wtedy version w app.json
 * też nie idzie do góry, więc consistency jest zachowana.
 */
export const APP_VERSION: string =
  (Constants.expoConfig?.version as string | undefined) || '0.4.2';

/**
 * Runtime zapisany w APK (`EXPO_RUNTIME_VERSION` w AndroidManifest). JEDYNY numer, po
 * którym aplikacja pozna, jaką paczkę natywną ma naprawdę zainstalowaną.
 *
 * Po co osobno, skoro jest `APP_VERSION`: ta bierze się z `app.json`, a `app.json`
 * przyjeżdża do aplikacji RAZEM Z PACZKĄ OTA. Po podbiciu wersji na 0.3.0 i wysłaniu tej
 * paczki na stary kanał każdy użytkownik APK 0.2.2 zaczął raportować 0.3.0 i sam siebie
 * uznał za aktualnego: nie dostał ani monitu o nowym APK, ani wpisu w changelogu, który
 * właśnie do niego był kierowany. Runtime siedzi w natywnym manifeście i OTA go nie rusza.
 */
export const NATIVE_RUNTIME: string | null = (() => {
  try {
    return Updates.runtimeVersion ?? null;
  } catch {
    return null;
  }
})();


/**
 * `versionCode` ZAINSTALOWANEGO APK (0.4.0 = 14, 0.4.1 = 15), albo null.
 *
 * Po co, skoro jest runtime: runtime zmienia się tylko przy zmianie kanału OTA, a wydanie
 * naprawcze zostaje na tym samym kanale. 0.4.0 i 0.4.1 mają oba runtime 1.4, więc nikt
 * z 0.4.0 nie dostał monitu o 0.4.1, mimo że tamto APK naprawia crash przy zamykaniu
 * aplikacji z ostatnich (Sentry 147164135). Numer builda rozróżnia je bez podbijania
 * runtime i bez utrzymywania kolejnego kanału OTA.
 *
 * Skąd: natywny moduł Sentry, który i tak jest w aplikacji i czyta PackageInfo (to stąd
 * bierze się `app_build` w zdarzeniach). expo-constants w SDK 52 oddaje puste
 * `platform.android`, a expo-application wymagałby nowego APK, czyli dokładnie tego,
 * czego tu brakuje. Wejście prywatne, więc całość w try/catch: brak numeru = stare
 * zachowanie (porównanie runtime).
 */
export async function nativeBuildNumber(): Promise<number | null> {
  try {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { NATIVE } = require('@sentry/react-native/dist/js/wrapper');
    const ctx: any = await NATIVE.fetchNativeDeviceContexts();
    const raw = ctx?.contexts?.app?.app_build ?? ctx?.app?.app_build;
    const n = parseInt(String(raw ?? ''), 10);
    return Number.isFinite(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

/**
 * User-Agent, ktory wysle odtwarzacz wideo, gdy nie dostanie wlasnego (expo-video 2.0.6, domyslny
 * z `Util.getUserAgent`). Podany w `headers` idzie dwa razy (setDefaultRequestProperties i
 * setUserAgent), a CDN mixdropa wiaze token z dokladnym UA, wiec dwa naglowki dawaly 403
 * (4.11.2026). Stad resolver pobiera strone z tym UA i nie podaje go odtwarzaczowi.
 *
 * Nazwa i wersja z PackageInfo przez natywny modul Sentry (patrz nativeBuildNumber), nie z
 * app.json, ktory przyjezdza z paczka OTA. AndroidXMedia3/1.4.0 jest stale dla runtime 1.4:
 * PRZY NOWYM APK z innym media3 trzeba podbic. Pomylka nie psuje grania: odtwarzacz dostaje
 * 403 i przechodzi na proxy.
 */
export async function playerUserAgent(): Promise<string | null> {
  try {
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const { NATIVE } = require('@sentry/react-native/dist/js/wrapper');
    const ctx: any = await NATIVE.fetchNativeDeviceContexts();
    const app = ctx?.contexts?.app ?? ctx?.app;
    const release = (Platform.constants as unknown as { Release?: string }).Release;
    if (!app?.app_name || !app?.app_version || !release) return null;
    return `${app.app_name}/${app.app_version} (Linux;Android ${release}) AndroidXMedia3/1.4.0`;
  } catch {
    return null;
  }
}

/** „0.3.0" → [0,3,0]. Człony nieliczbowe (np. „0.3.0-rc1") lecą na 0. */
function versionParts(v: string): number[] {
  return String(v || '').split('.').map((x) => parseInt(x, 10) || 0);
}

/**
 * Czy `candidate` jest NOWSZA niż `current`.
 *
 * Po co, skoro wcześniej wystarczyło `!==`: serwer trzyma numer najnowszego APK na
 * sztywno, a przy wydaniu 0.3.0 nie został podbity od razu. Porównanie „różne" kazało
 * wtedy KAŻDEMU użytkownikowi 0.3.0 zainstalować 0.2.2, czyli cofnąć się o wersję.
 * Złapane na emulatorze przed publikacją.
 */
export function isNewerVersion(candidate: string, current: string): boolean {
  const a = versionParts(candidate);
  const b = versionParts(current);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d !== 0) return d > 0;
  }
  return false;
}
