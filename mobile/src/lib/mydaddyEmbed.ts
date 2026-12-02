/**
 * Embed hostera hqporner (mydaddy.cc, hqwo.cc, starsze flyflv.com), używany też przez
 * pornoflix. `<source>` w embedzie wskazują na bigcdn/flyflv, a te adresy wiążą się z IP,
 * które pobrało embed (flyflv ma je wprost w ścieżce, `ip=`). Z VPS telefon dostawał 404,
 * więc wideo szło przez nasz serwer (force_proxy); od 2026-11-02 embed pobiera telefon.
 * Bez Referera strony z odtwarzaczem embed oddaje pustą stronę.
 */
import type { StreamLink } from '../types';
import { DESKTOP_UA, byQualityDesc, fetchHoster, mp4Link } from './hosterCommon';
import { AD_RE, FILE_RE, unpackPacker } from './packerHoster';

export const MYDADDY_EMBED_RE = /\/\/(?:[a-z0-9-]+\.)?(?:mydaddy|hqwo|flyflv)\.[a-z]{2,4}\//i;
const SOURCE_RE = /<source[^>]+src=["']((?:\/\/|https?:\/\/)[^"']+\.mp4[^"']*)["'](?:[^>]+title=["']([^"']+))?/gi;
// <source> spoza tych CDN-ów to reklama (tak samo w app/extractors/tubes/hqporner.py).
const CDN_HOST_RE = /\/\/(?:[a-z0-9-]+\.)?(?:bigcdn|hqwo|flyflv|hqwallcdn)\.[a-z]{2,4}\//i;
// Dowolny adres pliku wideo w rozpakowanym skrypcie (jak _HOSTER_FALLBACK_URL_RE w hoster.py).
const ANY_VIDEO_RE = /https?:\/\/[^\s"'<>]+\.(?:m3u8|mp4|mpd)(?:\?[^\s"'<>]*)?/gi;

/** flyflv nie podpisuje jakości, ma tylko `/hd/` albo `/sd/` w ścieżce. */
function flyflvQuality(url: string): string | null {
  if (/\/hd\//i.test(url)) return 'HD';
  if (/\/sd\//i.test(url)) return 'SD';
  return null;
}

/** Pierwszy adres z `re` (grupa `group`), który nie jest reklamą. */
function firstNonAd(re: RegExp, text: string, group: number): string | null {
  const g = new RegExp(re.source, re.flags.includes('g') ? re.flags : `${re.flags}g`);
  let m: RegExpExecArray | null;
  while ((m = g.exec(text))) {
    if (!AD_RE.test(m[group])) return m[group];
  }
  return null;
}

/**
 * Embed z JWPlayerem zamiast `<source>`: `file:` jawnie albo w spakowanym
 * eval(function(p,a,c,k,e,d)...). Backend przed przejściem na telefon miał ten zapas
 * (wspólny resolver hosterów); bez niego takie embedy szły do WebView (przeglad kodu
 * 2.11.2026). Na surowym tekście: unpackPacker sam zdejmuje `\'` w spakowanym ładunku.
 */
function jwplayerFile(raw: string): string | null {
  const direct = firstNonAd(FILE_RE, raw, 1);
  if (direct) return direct;
  const unpacked = unpackPacker(raw);
  if (!unpacked) return null;
  return firstNonAd(FILE_RE, unpacked, 1) || firstNonAd(ANY_VIDEO_RE, unpacked, 0);
}

export async function resolveMydaddyEmbed(embedUrl: string, pageReferer: string): Promise<StreamLink[]> {
  let raw: string;
  try {
    const r = await fetchHoster(
      embedUrl,
      { headers: { 'User-Agent': DESKTOP_UA, Referer: pageReferer } },
      15000,
    );
    if (!r.ok) return [];
    raw = await r.text();
  } catch {
    return [];
  }
  // hqwo trzyma <source> w stringu JS z cudzysłowami poprzedzonymi `\` (także `\'`
  // i `\\`, kolejność zamian jak w dawnym hqporner.py na backendzie).
  const embed = raw.replace(/\\"/g, '"').replace(/\\'/g, "'").replace(/\\\\/g, '\\');
  const embedReferer = `${new URL(embedUrl).origin}/`;
  const seen = new Set<string>();
  const links: StreamLink[] = [];
  SOURCE_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = SOURCE_RE.exec(embed))) {
    const url = m[1].startsWith('//') ? `https:${m[1]}` : m[1];
    if (seen.has(url) || !CDN_HOST_RE.test(url)) continue;
    seen.add(url);
    links.push(mp4Link(url, embedReferer, m[2]?.trim() || flyflvQuality(url)));
  }
  if (links.length === 0) {
    const file = jwplayerFile(raw);
    if (file) {
      const link = mp4Link(file, embedReferer, flyflvQuality(file));
      return [/\.m3u8/i.test(file) ? { ...link, type: 'm3u8' } : link];
    }
  }
  return links.sort(byQualityDesc);
}
