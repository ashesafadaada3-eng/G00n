/**
 * Mobile-side get_file → final CDN resolver.
 *
 * Tuby typu hdporn.gg / fullmovies.xxx serwują `<source>` = `.../get_file/...mp4`,
 * które 302-redirectuje na fpvcdn.com z IP FETCHERA wbitym w URL (`ip=<kto-pobrał>`).
 * Backend NIE może tego zresolwować (związałby fpvcdn z IP VPS → telefon 403), więc
 * oddaje get_file URL niezresolwowany. Ale ExoPlayer wywala się na tym cross-domain
 * redirekcie (gubi Referer / nie domyka) → fallback na proxy → „mignięcie".
 *
 * Fix: resolvujemy redirect TU, w JS na telefonie (fpvcdn bindje się do IP telefonu),
 * i podajemy ExoPlayerowi finalny CDN URL, bez redirectu, bez błędu, bez migotania,
 * bez proxy. Adres po przekierowaniu to `Response.url` (patrz resolveGetFile).
 */
import type { StreamLink } from '../types';
import { DESKTOP_UA, fetchHoster } from './hosterCommon';


/** get_file URL który wymaga in-session resolve (nie nasz proxy URL). */
export function isGetFileUrl(url: string): boolean {
  return /\/get_file\//.test(url) && !/\/proxy\//.test(url);
}

const _SOURCE_RE = /<source\s+src=['"]([^'"]+\/get_file\/[^'"]+\.mp4[^'"]*)['"][^>]*?(?:title|label)=['"]?([^'">]*)/gi;
const _SKIP_Q = /2160|1440|4k/i;

// rule34video (KVS) NIE ma <source> — cztery jakości siedzą we flashvars playera:
//   video_url: '…/get_file/…_360.mp4…'   video_url_text: '360p'
//   video_alt_url2: '…_720p.mp4…'        video_alt_url2_text: '720p'
// Token `v-acctoken` jest zbindowany do IP tego, kto pobrał stronę, więc dokładnie tak
// samo jak przy hdporn.gg musi to zrobić telefon, nie VPS.
const _FLASHVAR_URL_RE = /(video_(?:alt_)?url\d*)\s*:\s*'([^']+\/get_file\/[^']+\.mp4[^']*)'/g;
const _FLASHVAR_LABEL_RE = /(video_(?:alt_)?url\d*)_text\s*:\s*'([^']{1,12})'/g;

/** Etykiety jakosci z flashvars: nazwa zmiennej (`video_alt_url2`) -> `720p`. */
function flashvarLabels(html: string): Map<string, string> {
  const labels = new Map<string, string>();
  let lm: RegExpExecArray | null;
  _FLASHVAR_LABEL_RE.lastIndex = 0;
  while ((lm = _FLASHVAR_LABEL_RE.exec(html)) !== null) labels.set(lm[1], lm[2].trim());
  return labels;
}

/** Kolejnosc jakosci z flashvars: najlepsza pierwsza, nieznana na koncu. */
const flashvarRank = (q: string) => ({ '1080p': 0, '720p': 1, '480p': 2, '360p': 3 }[q.toLowerCase()] ?? 99);

/**
 * Pełny resolve dla hdporn.gg/fullmovies.xxx OD STRONY (nie od get_file URL).
 *
 * KLUCZOWE (z logów urządzenia 2026-06-06): get_file jest zbindowany do IP tego kto
 * załadował STRONĘ. Backend (VPS) ładuje stronę → get_file dla IP VPS → telefon fetchuje
 * → 410. Dlatego telefon musi sam załadować stronę (phone IP) → dostać phone-bound
 * get_file → follow 302 → fpvcdn z IP telefonu → ExoPlayer gra. Pomija 4K (martwe na fpvcdn).
 *
 * `quality` = preferowana etykieta z backendu (np. "720p"); fallback = pierwszy nie-4K.
 * Zwraca finalny CDN URL lub null (caller wtedy gra oryginał = proxy fallback).
 */
export async function resolveGetFilePage(
  pageUrl: string,
  quality?: string | null,
  referer?: string,
): Promise<string | null> {
  let html: string;
  try {
    const r = await fetchHoster(pageUrl, { headers: { 'User-Agent': DESKTOP_UA, Accept: 'text/html' } }, 10000);
    if (!r.ok) return null;
    html = await r.text();
  } catch {
    return null;
  }
  const wantQ = (quality || '').replace(/\s+/g, '').toLowerCase();
  let pick: string | null = null;
  let m: RegExpExecArray | null;
  _SOURCE_RE.lastIndex = 0;
  while ((m = _SOURCE_RE.exec(html)) !== null) {
    const q = (m[2] || '').trim();
    if (_SKIP_Q.test(q)) continue;
    let u = m[1];
    if (u.startsWith('//')) u = 'https:' + u;
    if (wantQ && q && q.replace(/\s+/g, '').toLowerCase() === wantQ) {
      pick = u;
      break; // dokładne dopasowanie jakości
    }
    if (!pick) pick = u; // pierwszy nie-4K jako fallback
  }

  // Brak <source> → spróbuj flashvars (rule34video). Etykiety leżą w osobnych polach
  // `<var>_text`, więc najpierw je zbieramy, potem dopasowujemy po nazwie zmiennej.
  if (!pick) {
    const labels = flashvarLabels(html);
    // Najlepsza dostępna jakość jako fallback, gdy backend nie podał preferencji.
    let best: { url: string; q: string } | null = null;
    let fm: RegExpExecArray | null;
    _FLASHVAR_URL_RE.lastIndex = 0;
    while ((fm = _FLASHVAR_URL_RE.exec(html)) !== null) {
      const q = labels.get(fm[1]) || '';
      if (_SKIP_Q.test(q)) continue;
      let u = fm[2];
      if (u.startsWith('//')) u = 'https:' + u;
      if (wantQ && q && q.replace(/\s+/g, '').toLowerCase() === wantQ) {
        best = { url: u, q };
        break; // dokładne dopasowanie jakości
      }
      if (!best || flashvarRank(q) < flashvarRank(best.q)) best = { url: u, q };
    }
    if (best) pick = best.url;
  }

  if (!pick) return null;
  const ref = referer || (() => {
    try {
      return new URL(pageUrl).origin + '/';
    } catch {
      return undefined;
    }
  })();
  return resolveGetFile(pick, ref);
}

/**
 * Follow get_file 302 → finalny CDN URL (z IP telefonu). Zwraca adres, pod którym plik
 * odpowiedział (CDN po przekierowaniu albo sam get_file, gdy serwuje direct), lub null
 * przy błędzie (caller wtedy gra oryginał = obecne zachowanie z fallbackiem).
 *
 * fetch w RN pomija `redirect: 'manual'` (whatwg-fetch go nie przekazuje, OkHttp sam idzie
 * za przekierowaniem), więc dawna pętla po nagłówku Location nigdy nie widziała 30x
 * i oddawała oryginalny get_file. Adres końcowy daje `Response.url`: RN bierze go
 * z ostatniego zapytania OkHttp (przeglad kodu 2.11.2026).
 */
export async function resolveGetFile(url: string, referer?: string): Promise<string | null> {
  let r: Response;
  try {
    r = await fetchHoster(url, {
      method: 'GET',
      headers: {
        'User-Agent': DESKTOP_UA,
        Range: 'bytes=0-1',
        ...(referer ? { Referer: referer } : {}),
      },
    }, 6000);
  } catch {
    return null;
  }
  // 4xx/5xx: caller zagra oryginał (proxy fallback).
  if (!r.ok) return null;
  return r.url || url;
}

/**
 * rule34video od razu na telefonie (zgloszenie 008e261d, 2026-10-12: "dziala, ale strasznie
 * wolno"). Wczesniej: resolve na serwerze, potem telefon i tak pobieral cala strone jeszcze
 * raz (242 KB, token v-acctoken jest zwiazany z IP pobierajacego) i robil przeskok przez
 * get_file, w sumie ok. 3,5 s po odpowiedzi serwera. Tu jedno pobranie strony na telefonie
 * i wszystkie jakosci z flashvars. Przekierowanie get_file -> boomio-cdn robi sam ExoPlayer
 * (302, potem 206 bez Referera, sprawdzone z IP domowego).
 */
export async function resolveRule34Page(pageUrl: string): Promise<StreamLink[]> {
  let html: string;
  try {
    const r = await fetchHoster(pageUrl, { headers: { 'User-Agent': DESKTOP_UA, Accept: 'text/html' } }, 10000);
    if (!r.ok) return [];
    html = await r.text();
  } catch {
    return [];
  }
  const labels = flashvarLabels(html);
  let origin = '';
  try {
    origin = new URL(pageUrl).origin;
  } catch {
    // zostaje pusty
  }
  const out: StreamLink[] = [];
  const seen = new Set<string>();
  let fm: RegExpExecArray | null;
  _FLASHVAR_URL_RE.lastIndex = 0;
  while ((fm = _FLASHVAR_URL_RE.exec(html)) !== null) {
    const q = labels.get(fm[1]) || '';
    if (_SKIP_Q.test(q)) continue;
    let u = fm[2];
    if (u.startsWith('//')) u = 'https:' + u;
    if (seen.has(u)) continue;
    seen.add(u);
    out.push({
      stream_url: u,
      direct_url: u,
      headers: { 'User-Agent': DESKTOP_UA, ...(origin ? { Referer: origin + '/' } : {}) },
      quality: q || null,
      type: 'mp4',
    } as StreamLink);
  }
  out.sort((a, b) => flashvarRank(a.quality || '') - flashvarRank(b.quality || ''));
  return out;
}
