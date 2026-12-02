/**
 * Keep-screen-on podczas odtwarzania (bug-reports 2026-07-18 `fcbaa933` i 2026-07-23
 * `c40fb79f`: "ekran gaśnie w trakcie oglądania", Android wygasza ekran po timeoucie,
 * bo dotyk nie pada, a samo granie wideo nie trzyma wake-locka).
 *
 * `expo-keep-awake` musi być jawną zależnością w package.json: kopia zagnieżdżona w
 * `node_modules/expo` nie była autolinkowana i moduł natywny nie trafiał do APK.
 * Best-effort, błąd to no-op, nie wywalony player.
 */
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';

const TAG = 'goon-player';

/** Trzymaj ekran włączony (idempotentne, natywka trzyma set tagów). */
export function keepScreenOn(): void {
  activateKeepAwakeAsync(TAG).catch(() => {});
}

/** Pozwól ekranowi gasnąć normalnie. */
export function allowScreenOff(): void {
  deactivateKeepAwake(TAG).catch(() => {});
}
