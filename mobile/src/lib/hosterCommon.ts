/**
 * Wspólne kawałki resolverów uruchamianych na telefonie (hostery i tuby z adresem
 * związanym z IP). Wcześniej każdy plik miał własną kopię.
 */
import type { StreamLink } from '../types';

/** UA desktopowego Chrome'a. porndoe (mobilny UA) i filemoon mają własne, celowo. */
export const DESKTOP_UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36';

/** Wynik resolvera hostera: gotowy adres do odtwarzacza albo powód porażki. */
export interface ResolveResult {
  url?: string;
  headers?: Record<string, string>;
  error?: string;
}

/** Host z listy albo jego subdomena (`www.` pomijamy). */
export function hostIn(url: string, hosts: ReadonlySet<string>): boolean {
  if (!url) return false;
  try {
    const host = new URL(url).hostname.toLowerCase().replace(/^www\./, '');
    if (hosts.has(host)) return true;
    for (const h of hosts) {
      if (host.endsWith('.' + h)) return true;
    }
  } catch {}
  return false;
}

/**
 * fetch dla resolverow na telefonie z limitem na cale pobranie, razem z trescia (r.text()).
 * OkHttp w RN nie ma zadnych timeoutow, wiec zawieszony CDN albo zerwane polaczenie po
 * zmianie sieci trzymaly "Resolving..." w nieskonczonosc (przeglad kodu 2.11.2026).
 * Abort po zakonczonym pobraniu nic nie robi. Druga kopia (`fetchWithTimeout`) kasowala
 * licznik po naglowkach, wiec tresc strony hqporner, pornoflix, mydaddy, rule34video i get_file
 * czytala sie bez limitu; usunieta 12.11.2026, wszyscy wolaja te funkcje.
 */
export function fetchHoster(url: string, init: RequestInit = {}, ms = 15_000): Promise<Response> {
  const ctrl = new AbortController();
  setTimeout(() => ctrl.abort(), ms);
  return fetch(url, { ...init, signal: ctrl.signal });
}

/**
 * Link mp4 grany wprost z telefonu. Oba pola na ten sam adres: `stream_url` przepuszcza
 * go przez wybór jakości (filtr `!!stream_url`), `direct_url` gra openAsVideo.
 */
export function mp4Link(url: string, referer: string, quality: string | null, ua = DESKTOP_UA): StreamLink {
  return { stream_url: url, direct_url: url, headers: { Referer: referer, 'User-Agent': ua }, quality, type: 'mp4' };
}

/**
 * Etykieta jakości → wysokość w pikselach (`1080p` → 1080, `4K` → 2160, `HD` → 720,
 * `SD` → 480); nieznana = 0. Wspólne dla wyboru jakości i sortowania linków z resolverów.
 */
export function qualityToInt(q: string | null | undefined): number {
  if (!q) return 0;
  const s = q.toLowerCase();
  if (s.includes('4k') || s.includes('uhd')) return 2160;
  if (s.includes('2k') || s.includes('qhd')) return 1440;
  const m = s.match(/\d+/);
  if (m) return parseInt(m[0], 10);
  if (s.includes('fhd')) return 1080;
  if (s.includes('hd')) return 720;
  if (s.includes('sd')) return 480;
  return 0;
}

/**
 * Do `sort`: najwyższa jakość pierwsza. Same cyfry dawały flyflv (`HD`/`SD`) remis i SD
 * potrafiło wyjść przed HD (przeglad kodu 2.11.2026).
 */
export function byQualityDesc(a: StreamLink, b: StreamLink): number {
  return qualityToInt(b.quality) - qualityToInt(a.quality);
}
