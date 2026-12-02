/**
 * Mobile-side DoodStream resolver.
 *
 * Powód: VPS Hetzner IP dostaje Cloudflare Turnstile gate dla playmogo/dood
 * embed pages (5KB challenge response). Mobile IP user'a (T-Mobile/PLAY/wifi)
 * pewnie nie triggers CAPTCHA, embed page renderuje pełny HTML z player JS,
 * w którym jest `pass_md5` token + `splash_error` key. To wystarczy do
 * obliczenia direct mp4 URL.
 *
 * Algorithm (reverse-engineered z porn-app APK, com.streamdev.aiostreamer
 * via jadx, class `defpackage/rs0.java`):
 *
 *   1. Replace /d/ → /e/ w URL (playmogo używa obu)
 *   2. Fetch embed page z Chrome DESKTOP_UA + Referer = source page
 *   3. Regex w HTML:
 *        token  = $.get('/pass_md5/<TOKEN>',  ← pierwszy parametr
 *        key    = $.get('/?op=splash_error', '<KEY>');  ← drugi parametr
 *   4. Fetch https://<host>/pass_md5/<TOKEN> → response body = base URL
 *   5. Final URL = base + key (od porn-app: append key to base)
 *      + ?token=<KEY> jak w starszym format też się próbuje
 *   6. ExoPlayer plays z headers Referer = embed page
 *
 * Wspierane DoodStream variants (pelna lista w DOOD_HOSTS):
 *   playmogo, doodstream, dood.*, d0000d, dooood, do0od, do7go, ds2play
 *
 * Returns: { url, headers } gdy sukces, lub { error } gdy fail. Fail może
 * znaczyć CAPTCHA gate dla user IP, wtedy fallback do WebView.
 */
import { DESKTOP_UA, hostIn, type ResolveResult, fetchHoster } from './hosterCommon';

const DOOD_HOSTS = new Set([
  'playmogo.com',
  // doply.net 301 → playmogo.com (verified 2026-05-15, doodcdn.io scripts +
  // pass_md5 endpoint w body). 205 mango movies origin='mangoporn:doply'.
  'doply.net',
  'doodstream.com', 'doodporn.com',
  'dood.la', 'dood.li', 'dood.ws', 'dood.so', 'dood.to',
  'dood.watch', 'dood.work', 'dood.yt', 'dood.re',
  'ds2play.com', 'ds2video.com',
  'd000d.com', 'd0o0d.com', 'do0od.com', 'do7go.com',
  'dooood.com', 'd0000d.com',
  // myvidplay.com: 301 -> playmogo.com (doodcdn clone). Najczęstszy hoster freeomovie
  // (63 filmy); bez tego isDoodStream() false -> WebView -> nie gra (report 8f8c10c0).
  'myvidplay.com',
]);


export function isDoodStream(url: string): boolean {
  return hostIn(url, DOOD_HOSTS);
}


function randomString(n: number): string {
  const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  let out = '';
  for (let i = 0; i < n; i++) out += chars[Math.floor(Math.random() * chars.length)];
  return out;
}

// Błędy które warto powtórzyć (świeży fetch embeda = nowy token / inny CF routing).
// playmogo/dood są FLAKY: ten sam URL daje raz Turnstile-gate (brak pass_md5), raz
// pass_md5='RELOAD' (token zużyty/wygasł), raz pełny player. Zweryfikowane 2026-06-06
// cross-IP (Bright Data): 5 prób = 2× gate, 1× RELOAD, 1× zły token (200 text/html),
// 1× 206 video/mp4. Bez retry mobile trafiał na fail → WebView „loading w nieskończoność"
// (bug-report 62e78c9a porndish). Realne IP telefonu (carrier) gating'uje rzadziej niż
// Bright Data, więc 3 próby zwykle łapią sukces.
const _RETRYABLE = new Set([
  'no_pass_md5_in_html',
  'pass_md5_empty_response',
  'pass_md5_reload',
  'no_splash_error_or_token',
  'captcha_gate (mobile IP also blocked?)',
]);

function _isRetryable(err?: string): boolean {
  return !!err && _RETRYABLE.has(err);
}

export async function resolveDoodStream(
  embedUrl: string,
  sourceUrl?: string,
): Promise<ResolveResult> {
  if (!isDoodStream(embedUrl)) return { error: 'not_doodstream' };
  let last: ResolveResult = { error: 'no_attempt' };
  for (let attempt = 0; attempt < 3; attempt++) {
    last = await _resolveDoodStreamOnce(embedUrl, sourceUrl);
    if (last.url) return last; // sukces
    if (!_isRetryable(last.error)) return last; // permanentny błąd (deleted, http 4xx/5xx), nie retry
    // retryable (gate/RELOAD/stale token) → kolejna próba pobiera embed na nowo (nowy token)
  }
  return last;
}

async function _resolveDoodStreamOnce(
  embedUrl: string,
  sourceUrl?: string,
): Promise<ResolveResult> {
  // /d/ (download page) → /e/ (embed player page). Embed ma JS z pass_md5,
  // download page ma countdown + button. Porn-app rs0.java: linia 38.
  const url = embedUrl.replace('/d/', '/e/');
  const initialHost = new URL(url).hostname;
  const referer = sourceUrl || `https://${initialHost}/`;

  // Fetch embed page. WAŻNE: d0000d.com (i kilka innych dood mirrorów) robi
  // server-side 30x redirect do playmogo.com gdy CF challenge solved, wtedy
  // pass_md5 endpoint musi iść na host PO redirekcie (playmogo), nie na
  // original (d0000d). Bug-report e9ba57d9 + 001a72c7 2026-05-16: scena
  // "przekierowuje na stronę" bo resolver kierował pass_md5 na d0000d/
  // post-redirect 404.
  //
  // Przekierowania przechodzi sam OkHttp: fetch w RN pomija `redirect: 'manual'`
  // (whatwg-fetch go nie przekazuje), wiec dawna petla po Location nigdy nie widziala 30x.
  // Host po przekierowaniu daje `r.url`, RN bierze go z ostatniego zapytania OkHttp
  // (przeglad kodu 2.11.2026).
  let host = initialHost;
  try {
    const r = await fetchHoster(url, {
      method: 'GET',
      headers: { 'User-Agent': DESKTOP_UA, 'Referer': referer },
    });
    if (!r.ok) return { error: `embed http ${r.status}` };
    const html = await r.text();
    try {
      host = new URL(r.url || url).hostname;
    } catch {}
    return await _continueAfterFetch(html, host, referer);
  } catch (e: any) {
    return { error: `embed fetch fail: ${e?.message || e}` };
  }
}

async function _continueAfterFetch(
  html: string,
  host: string,
  referer: string,
): Promise<ResolveResult> {

  // Usunięte wideo. UWAGA: sam wariant 'video not found' NIE wystarcza, playmogo/doply
  // renderuje "<h1>Not Found</h1> video you are looking for is not found" (zgłoszenie
  // b52470be), więc dokładna fraza nie pada. Co gorsza strona MIMO TO wystawia token
  // pass_md5, a CDN oddaje jakiś plik, więc bez tej detekcji resolver uznaje usunięte
  // wideo za sukces i user dostaje placeholder albo "Source error" z ExoPlayera.
  // `no_video_` to obrazek-zaślepka (i.doodcdn.io/img/no_video_3.svg), najpewniejszy marker.
  //
  // 2026-10-02: szablon playera playmogo ma ten sam blok „Not Found" ZAWSZE, tylko ukryty
  // klasa `d-none` (<div class="... d-none"><img src=".../no_video_3.svg"><h1>Not Found</h1>).
  // Stare sprawdzanie samych slow uznawalo wiec KAZDY film za usuniety, resolver poddawal
  // sie od razu i cala rodzina (myvidplay, playmogo, doply) szla do WebView z klikanym
  // Cloudflare, choc pass_md5 jest w HTML, a adres gra bez zadnej weryfikacji (206
  // video/mp4, sprawdzone z IP domowego). Naprawde usuniety film ma tytul „Video not
  // found", blok bez `d-none` i nie ma pass_md5.
  const _low = html.toLowerCase();
  const notFoundHidden = /class="[^"]*\bd-none\b[^"]*"\s*>\s*<img[^>]*no_video_/i.test(html);
  const titleNotFound = /<title>[^<]*not found/i.test(html);
  if (
    titleNotFound ||
    _low.includes('video has been deleted') ||
    _low.includes('file was deleted') ||
    (!notFoundHidden &&
      (_low.includes('video not found') || _low.includes('is not found') || _low.includes('no_video_')))
  ) {
    return { error: 'video_deleted' };
  }

  // pass_md5: '$.get('/pass_md5/<HASH>/<KEY>', ...)'. KEY = last path segment;
  // identical do `?token=<KEY>` w makePlay/splash_error. 2026-05-15 playmogo
  // przeszło z 2-arg splash_error (key jako drugi parametr) na 1-arg z token
  // inside URL, trzymamy KEY z path zamiast osobnego regex matchu.
  const passMatch = html.match(/\$\.get\(\s*['"]\/(pass_md5\/[^'"]+)['"]/);
  if (!passMatch) {
    // Brak pass_md5 = pełny captcha gate (5KB body z VPS IP), pusta strona, etc.
    // Tu odsyłamy do WebView fallback. Sam `turnstile` w HTML nie wystarcza,
    // pełna strona playera ZAWIERA opcjonalny turnstile container.
    if (html.length < 2000 || /challenge-platform/i.test(html)) {
      return { error: 'captcha_gate (mobile IP also blocked?)' };
    }
    return { error: 'no_pass_md5_in_html' };
  }

  // Extract KEY = last segment of pass_md5 path: "pass_md5/<HASH>/<KEY>"
  const passPath = passMatch[1];
  const keyFromPath = passPath.split('/').pop();
  if (keyFromPath) {
    return await fetchFinalUrl(host, passPath, keyFromPath, referer);
  }

  // Legacy fallback: 2-arg splash_error (stary format, jeszcze może być na dood mirrorach)
  const splashMatch = html.match(/\$\.get\(\s*['"]\/\?op=splash_error[^'"]*['"]\s*,\s*['"]([^'"]+)['"]/);
  if (splashMatch) {
    return await fetchFinalUrl(host, passPath, splashMatch[1], referer);
  }
  const tokenMatch = html.match(/\?token=([^&"']+)/);
  if (!tokenMatch) return { error: 'no_splash_error_or_token' };
  return await fetchFinalUrl(host, passPath, tokenMatch[1], referer);
}

/** Ponizej tego to nie film (najmniejsze prawdziwe pliki playmogo maja dziesiatki MB). */
const MIN_VIDEO_BYTES = 2_000_000;

/** Pelny rozmiar pliku z Content-Range; null, gdy nie da sie ustalic (wtedy probujemy grac). */
async function probeSize(url: string, referer: string): Promise<number | null> {
  try {
    const r = await fetchHoster(
      url,
      { method: 'GET', headers: { 'User-Agent': DESKTOP_UA, Referer: referer, Range: 'bytes=0-1' } },
      8_000,
    );
    const total = (r.headers.get('content-range') || '').match(/\/(\d+)\s*$/);
    return total ? parseInt(total[1], 10) : null;
  } catch {
    return null;
  }
}

async function fetchFinalUrl(
  host: string,
  passMd5Path: string,
  key: string,
  referer: string,
): Promise<ResolveResult> {
  const passUrl = `https://${host}/${passMd5Path}`;

  let baseUrl: string;
  try {
    const r = await fetchHoster(passUrl, {
      method: 'GET',
      headers: { 'User-Agent': DESKTOP_UA, 'Referer': referer },
    });
    if (!r.ok) return { error: `pass_md5 http ${r.status}` };
    baseUrl = (await r.text()).trim();
    if (!baseUrl) return { error: 'pass_md5_empty_response' };
    // DoodStream zwraca literalnie "RELOAD" (lub inny nie-URL) gdy token pass_md5
    // jest zużyty/wygasł — trzeba przeładować embed po świeży token. Bez tej walidacji
    // budowaliśmy `RELOAD<suffix>?token=...` → ExoPlayer „no extractors" → WebView.
    if (!/^https?:\/\//i.test(baseUrl)) return { error: 'pass_md5_reload' };
  } catch (e: any) {
    return { error: `pass_md5 fetch fail: ${e?.message || e}` };
  }

  // Final URL construction. Porn-app format (z rs0.java): base + randomChars + ?token=<key>&expiry=<timestamp>
  // (animdl używa randomChars per dood spec; key idzie jako token query param).
  const randomSuffix = randomString(10);
  const expiry = Date.now();
  const finalUrl = `${baseUrl}${randomSuffix}?token=${key}&expiry=${expiry}`;

  // Uciety plik: strona wyglada normalnie (blok „Not Found" ukryty, jest pass_md5), ale CDN
  // oddaje 96 KB z naglowkiem mp4 na kilka MB, ExoPlayer konczy na EOFException („Source
  // error"), a potem WebView z reklamami (zgloszenie 2ac73005, 14.11.2026: myvidplay; inne pliki
  // playmogo maja 86 MB do 1,7 GB). Dwa bajty z zakresem podaja pelny rozmiar; ten sam adres
  // przyjmuje kolejne zapytania z zakresem, wiec odtwarzacz dalej go dostaje.
  const size = await probeSize(finalUrl, referer);
  if (size !== null && size < MIN_VIDEO_BYTES) return { error: 'video_deleted' };

  return {
    url: finalUrl,
    headers: {
      'User-Agent': DESKTOP_UA,
      'Referer': referer,
    },
  };
}
