/**
 * Mixdrop rozwiazywany na telefonie. Adres mp4 na mxcontent.net jest zwiazany z IP pobierajacego
 * strone (token z VPS daje 403 na telefonie), wiec bez tego cale filmy szly przez proxy VPS: ok.
 * 1100 odtworzen tygodniowo (pandamovies, mangoporn, xmoviesforyou, 4.11.2026).
 *
 * Token jest zwiazany z IP i z DOKLADNYM User-Agentem pobierajacego strone, a wysylac go ma
 * odtwarzacz. Strone pobieramy wiec z UA odtwarzacza i nie podajemy mu wlasnego (appVersion.ts).
 *
 * Strona /e/<id> ma P.A.C.K.E.R., po rozpakowaniu `MDCore.wurl="//host/v2/<id>.mp4?s=..&e=.."`.
 * Domeny zmieniaja sie co chwila (mixdrop.*, miixdrop, miiixdrop, m1xdrop, mxdrop), stad wzorzec.
 */
import { playerUserAgent } from './appVersion';
import { fetchHoster, type ResolveResult } from './hosterCommon';
import { unpackPacker } from './packerHoster';

const MIXDROP_HOST_RE = /^(?:www\.)?(?:mi+xdrop|m1xdrop|mxdrop)\.[a-z]{2,}$/i;
const WURL_RE = /MDCore\.wurl\s*=\s*"([^"]+\.mp4[^"]*)"/;
const DEAD_RE = /can't find the video|WE ARE SORRY/i;

export function isMixdropHoster(url: string): boolean {
  try {
    return MIXDROP_HOST_RE.test(new URL(url).hostname);
  } catch {
    return false;
  }
}

export async function resolveMixdropHoster(embedUrl: string, sourceUrl?: string): Promise<ResolveResult> {
  // Przyciski linkuja strone pliku /f/<id>; packer jest tylko na stronie playera /e/<id>.
  const url = embedUrl.replace('/f/', '/e/');
  const userAgent = await playerUserAgent();
  if (!userAgent) return { error: 'no_player_ua' };
  let html: string;
  let finalUrl = url;
  try {
    const r = await fetchHoster(url, {
      method: 'GET',
      headers: {
        'User-Agent': userAgent,
        // Bez Accept mixdrop oddaje dla zywego pliku pusta strone bez packera.
        Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        ...(sourceUrl ? { Referer: sourceUrl } : {}),
      },
    });
    if (!r.ok) return { error: `embed http ${r.status}` };
    html = await r.text();
    finalUrl = r.url || url;
  } catch (e: any) {
    return { error: `embed fetch fail: ${e?.message || e}` };
  }

  const unpacked = unpackPacker(html);
  const m = unpacked ? unpacked.match(WURL_RE) : null;
  if (!m) return { error: DEAD_RE.test(html) ? 'video_deleted' : 'no_video_url' };

  const video = m[1].startsWith('//') ? `https:${m[1]}` : m[1];
  let origin = '';
  try {
    origin = `${new URL(finalUrl).origin}/`;
  } catch {}
  return {
    url: video,
    headers: origin ? { Referer: origin } : undefined,
  };
}
