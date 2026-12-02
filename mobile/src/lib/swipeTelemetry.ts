/**
 * Kolejka zdarzen feedu Swipe → `POST /clips/events`.
 *
 * Zdarzenia zbieramy w pamieci i wysylamy paczka: co 5 s, przy 10 zdarzeniach albo gdy
 * aplikacja schodzi w tlo. Jeden request na kilka swipe'ow zamiast requestu na kazdy gest;
 * telemetria NIE MOZE psuc ogladania, wiec bledy sieci polykamy, a paczka, ktora padla na
 * sieci albo 5xx, wraca do kolejki (max 200 zdarzen, starsze wypadaja).
 *
 * Sesja (`sessionId`) = jedno wejscie w zakladke Swipe; nowy seed (pull-to-refresh) tez
 * zaczyna nowa sesje, zeby po stronie serwera dalo sie liczyc „ile klipow na posiedzenie".
 */
import { AppState, type AppStateStatus } from 'react-native';

import { ApiError, type GoonClient } from '../api';
import type { ClipEventIn } from '../types';

const FLUSH_MS = 5000;
const FLUSH_AT = 10;
const MAX_QUEUE = 200;

export function newSessionId(): string {
  return Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-6);
}

export class SwipeTelemetry {
  private queue: ClipEventIn[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  private appStateSub: { remove: () => void } | null = null;
  private inflight = false;

  constructor(private client: GoonClient, public sessionId: string) {}

  start(): void {
    this.appStateSub = AppState.addEventListener('change', (s: AppStateStatus) => {
      if (s !== 'active') void this.flush();
    });
  }

  stop(): void {
    this.appStateSub?.remove();
    this.appStateSub = null;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    void this.flush();
  }

  push(ev: ClipEventIn): void {
    this.queue.push(ev);
    if (this.queue.length > MAX_QUEUE) this.queue.splice(0, this.queue.length - MAX_QUEUE);
    if (this.queue.length >= FLUSH_AT) {
      void this.flush();
      return;
    }
    if (!this.timer) {
      this.timer = setTimeout(() => {
        this.timer = null;
        void this.flush();
      }, FLUSH_MS);
    }
  }

  async flush(): Promise<void> {
    if (this.inflight || !this.queue.length) return;
    const batch = this.queue.splice(0, 100);
    this.inflight = true;
    try {
      await this.client.postClipEvents(this.sessionId, batch);
    } catch (e) {
      // 4xx: serwer odrzucil paczke i odrzuci ja znowu (zdarzenia nie maja id, a 422
      // blokowalo nowsze na zawsze), wiec przepada (przeglad kodu 2.11.2026).
      if (e instanceof ApiError && e.status >= 400 && e.status < 500) return;
      // Siec albo 5xx: wracaja na poczatek kolejki; przy trwalej awarii MAX_QUEUE je przycina.
      this.queue.unshift(...batch);
    } finally {
      this.inflight = false;
    }
  }
}

/**
 * Jak zakonczylo sie ogladanie klipu, gdy uzytkownik go opuszcza.
 *   complete: obejrzal co najmniej raz do konca (petla) albo >= 80 % dlugosci,
 *   skip: uciekl przed uplywem 2 s,
 *   impression: wszystko pomiedzy (dwell_ms mowi serwerowi, czy to byl plus).
 */
export function leaveKind(
  dwellMs: number,
  loops: number,
  positionSec: number,
  durationSec: number | null,
): 'complete' | 'skip' | 'impression' {
  if (loops >= 1) return 'complete';
  if (durationSec && durationSec > 0 && positionSec >= 0.8 * durationSec) return 'complete';
  if (dwellMs < 2000) return 'skip';
  return 'impression';
}
