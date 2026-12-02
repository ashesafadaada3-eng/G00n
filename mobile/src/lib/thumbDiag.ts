/**
 * Diagnostyka miniatur do auto-contextu zgloszenia (BugReportFAB).
 *
 * Zgloszenia 9a5d2416 (19.11.2026) i 437416df (22.11): po scaleniu scen i powrocie do listy
 * kafelki sa puste. Na emulatorze sie nie powtarza, a na zrzucie srodek kafelka zaslania ▶,
 * wiec nie widac, czy pod spodem kreci sie ladowanie, jest blad (🎬), czy obrazek po cichu
 * zniknal (expo-image 2.0.7 czysci widok po trafieniu na zwolniona bitmape i nic go nie
 * przeladowuje, a stan w JS zostaje 'loaded'). Liczymy wiec stany zamontowanych miniatur
 * i ostatnie bledy ladowania. Pusta lista przy L=wszystkie i E=0 to cichy blad natywny,
 * duzo E to bledy ladowania z komunikatem.
 */

type Status = 'loading' | 'loaded' | 'error' | 'empty';

const mounted = new Map<string, Status>();
const errors: { at: number; msg: string; host: string }[] = [];
const MAX_ERRORS = 50;
const WINDOW_MS = 10 * 60 * 1000;

export function noteThumbStatus(id: string, status: Status): void {
  mounted.set(id, status);
}

export function dropThumb(id: string): void {
  mounted.delete(id);
}

export function noteThumbError(url: string | null | undefined, msg: string | undefined): void {
  let host = '?';
  try {
    host = url ? new URL(url).hostname.replace(/^www\./, '') : '?';
  } catch {
    // zostaje '?'
  }
  errors.push({ at: Date.now(), msg: (msg || '?').replace(/\s+/g, ' ').slice(0, 80), host });
  if (errors.length > MAX_ERRORS) errors.shift();
}

/** Np. `L38/W0/E0/N2 err10m=0` albo `L12/W0/E26/N0 err10m=26 last=api.goon-foss.org "..." 40s`. */
export function getThumbDiag(): string | null {
  if (mounted.size === 0 && errors.length === 0) return null;
  const n = { loaded: 0, loading: 0, error: 0, empty: 0 };
  for (const s of mounted.values()) n[s] += 1;
  const now = Date.now();
  const recent = errors.filter((e) => now - e.at <= WINDOW_MS);
  let out = `L${n.loaded}/W${n.loading}/E${n.error}/N${n.empty} err10m=${recent.length}`;
  const last = recent[recent.length - 1];
  if (last) out += ` last=${last.host} "${last.msg}" ${Math.round((now - last.at) / 1000)}s`;
  return out;
}
