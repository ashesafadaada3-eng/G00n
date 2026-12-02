/**
 * Mobile-side sxyprn.com resolver.
 *
 * Token wideo sxyprn jest bound do IP które POBRAŁO stronę /post/<id>.html (audit
 * 2026-06-11: ten sam signed URL → 1024B realnego wideo z IP VPS, 10B placeholder z
 * innego IP). Backend resolvuje z VPS → telefon dostaje URL bound do IP VPS → direct
 * daje 10-bajtowy placeholder → ExoPlayer fail → fallback na proxy → CAŁE wideo (setki
 * MB) przez Hetzner przy KAŻDYM playbacku.
 *
 * Fix: telefon sam pobiera stronę (phone IP) → `data-vnfo` token bound do telefonu →
 * transform boo/ssut51 (port z app/extractors/tubes/sxyprn.py) → gra direct, zero VPS.
 * Ten sam wzorzec co pornxpResolver/getfileResolver (resolve od strony, na urządzeniu).
 */
import type { StreamLink } from '../types';
import { DESKTOP_UA, mp4Link, fetchHoster } from './hosterCommon';


const _VNFO_RE = /data-vnfo='([^']+)'/;
const _B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

// Diagnostyka: bug-report "sxyprn ładuje reklamy zamiast wideo" jest NIEreprodukowalny
// z naszych IP (strona zwraca data-vnfo → resolver działa), więc podejrzenie na
// region/IP-gate po stronie usera. Zapamiętujemy powód OSTATNIEGO resolve i doklejamy go
// do auto-contextu zgłoszenia (BugReportFAB) — przy kolejnym raporcie zobaczymy CO sxyprn
// realnie zwrócił temu userowi (http status / challenge / brak vnfo / ok_N), bez pytania.
let _lastDiag: { at: number; reason: string } | null = null;
function _diag(reason: string): void {
  _lastDiag = { at: Date.now(), reason };
}
/** Powód ostatniego resolve sxyprn + wiek w sekundach (null gdy nic jeszcze). */
export function getSxyprnDiag(): string | null {
  if (!_lastDiag) return null;
  const ageS = Math.round((Date.now() - _lastDiag.at) / 1000);
  return `${_lastDiag.reason} ${ageS}s ago`;
}

/** Suma cyfr w stringu (ssut51 z main2.js). */
function ssut51(s: string): number {
  let sum = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 48 && c <= 57) sum += c - 48;
  }
  return sum;
}

/** base64-encode ASCII string (self-contained, bez atob/Buffer). */
function b64encode(str: string): string {
  let out = '';
  for (let i = 0; i < str.length; i += 3) {
    const a = str.charCodeAt(i);
    const b = i + 1 < str.length ? str.charCodeAt(i + 1) : NaN;
    const c = i + 2 < str.length ? str.charCodeAt(i + 2) : NaN;
    out += _B64[a >> 2];
    out += _B64[((a & 3) << 4) | (isNaN(b) ? 0 : b >> 4)];
    out += isNaN(b) ? '=' : _B64[((b & 15) << 2) | (isNaN(c) ? 0 : c >> 6)];
    out += isNaN(c) ? '=' : _B64[c & 63];
  }
  return out;
}

/** base64url-safe `<ss>-sxyprn.com-<es>` z `+`→`-`, `/`→`_`, `=`→`.` (boo z main2.js). */
function boo(ss: number, es: number): string {
  return b64encode(`${ss}-sxyprn.com-${es}`)
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=/g, '.');
}

/**
 * Pobiera stronę sxyprn NA TELEFONIE i transformuje `data-vnfo` URL-e na grywalne
 * .vid mp4 (phone-IP-bound, grają direct). Zwraca [] gdy brak/dead (caller spada na
 * backend/WebView). Mirror app/extractors/tubes/sxyprn.py.
 */
export async function resolveSxyprnPage(pageUrl: string): Promise<StreamLink[]> {
  let html: string;
  try {
    const r = await fetchHoster(pageUrl, { headers: { 'User-Agent': DESKTOP_UA, Accept: 'text/html' } });
    if (!r.ok) {
      _diag(`http_${r.status}`);
      return [];
    }
    html = await r.text();
  } catch {
    _diag('fetch_error');
    return [];
  }
  // DIAGNOSTYKA MUSI BYĆ CZYSTO OBSERWACYJNA — najpierw prawdziwy sygnał (data-vnfo),
  // dopiero potem "dlaczego nie ma". Wcześniejsza wersja gate'owała na wzorcu challenge
  // PRZED sprawdzeniem vnfo, a `challenge-platform` to skrypt Cloudflare JSD wstrzykiwany
  // do KAŻDEJ strony za CF (bez żadnego challenge) → false positive → return [] na DOBRYCH
  // stronach → phone-resolve padał wszystkim → WebView z reklamami. Regresja 2026-07-22,
  // naprawiona 2026-07-26. Nigdy nie przerywaj resolve na podstawie heurystyki tekstowej.
  const m = _VNFO_RE.exec(html);
  if (!m) {
    if (html.includes('Post Not Found')) {
      _diag('post_not_found'); // usunięty post
      return [];
    }
    // Brak vnfo → DOPIERO teraz diagnozuj powód. Prawdziwy challenge (nie JSD-script):
    // interstitial CF/Turnstile zamiast strony z playerem.
    if (/cf-challenge|turnstile|Just a moment|Attention Required|Checking your browser/i.test(html)) {
      _diag(`challenge_${html.length}b`);
      return [];
    }
    // Pełna strona bez vnfo (zmiana struktury) vs krótki interstitial, rozróżnia długość.
    _diag(`no_vnfo_${html.length}b`);
    return [];
  }
  let vnfo: Record<string, unknown>;
  try {
    vnfo = JSON.parse(m[1]);
  } catch {
    _diag('vnfo_parse_err');
    return [];
  }
  const links: StreamLink[] = [];
  for (const src of Object.values(vnfo)) {
    if (typeof src !== 'string' || !src.startsWith('/cdn/')) continue;
    const tmp = src.split('/');
    if (tmp.length < 8) continue;
    const s6 = ssut51(tmp[6]);
    const s7 = ssut51(tmp[7]);
    const ts = parseInt(tmp[5], 10);
    if (Number.isNaN(ts)) continue;
    tmp[1] = tmp[1] + '8' + '/' + boo(s6, s7);
    tmp[5] = String(ts - s6 - s7);
    const full = 'https://sxyprn.com' + tmp.join('/');
    links.push(mp4Link(full, 'https://sxyprn.com/', 'auto'));
  }
  _diag(links.length > 0 ? `ok_${links.length}` : 'vnfo_empty');
  return links;
}
