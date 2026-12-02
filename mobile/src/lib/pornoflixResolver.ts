/**
 * pornoflix.com (lustro hqporner, ratuje skasowane tam sceny). Strona podaje plik w JSON-LD
 * `contentUrl` w jednej z dwóch postaci, mniej więcej po równo:
 *
 * - `cdn.veporn.com/<slug>.mp4`: zwykły plik, gra z każdego IP i bez Referera,
 * - embed mydaddy, ten sam co na hqporner (mydaddyEmbed.ts).
 *
 * Pusty wynik = spadamy na backend (plik veporn albo embed w WebView).
 */
import type { StreamLink } from '../types';
import { DESKTOP_UA, fetchHoster, mp4Link } from './hosterCommon';
import { MYDADDY_EMBED_RE, resolveMydaddyEmbed } from './mydaddyEmbed';

const PAGE_REFERER = 'https://pornoflix.com/';
const CONTENT_URL_RE = /"contentUrl"\s*:\s*"([^"]+)"/;

export async function resolvePornoflixPage(pageUrl: string): Promise<StreamLink[]> {
  let contentUrl: string;
  try {
    const r = await fetchHoster(pageUrl, { headers: { 'User-Agent': DESKTOP_UA } }, 15000);
    if (!r.ok) return [];
    const m = CONTENT_URL_RE.exec(await r.text());
    if (!m) return [];
    contentUrl = m[1].replace(/\\\//g, '/');
  } catch {
    return [];
  }
  if (/^https?:\/\/cdn\.veporn\.com\//i.test(contentUrl)) {
    return [mp4Link(contentUrl, PAGE_REFERER, null)];
  }
  return MYDADDY_EMBED_RE.test(contentUrl) ? resolveMydaddyEmbed(contentUrl, PAGE_REFERER) : [];
}
