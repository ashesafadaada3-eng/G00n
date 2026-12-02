/**
 * hqporner.com: strona ma iframe hostera w `<div id="playerWrapper">`, a obok 2-3 iframe
 * z reklamami, dlatego szukamy tylko w środku wrappera i sprawdzamy host. Embed pobiera
 * telefon (mydaddyEmbed.ts), bo adres pliku wiąże się z IP pobierającego.
 *
 * Pusty wynik = spadamy na backend, który oddaje ten sam embed jako hoster (WebView).
 */
import type { StreamLink } from '../types';
import { DESKTOP_UA, fetchHoster } from './hosterCommon';
import { MYDADDY_EMBED_RE, resolveMydaddyEmbed } from './mydaddyEmbed';

const PAGE_REFERER = 'https://hqporner.com/';
const WRAPPER_RE = /<div[^>]+id=["']?playerWrapper["']?[^>]*>([\s\S]*?)<\/div>/i;
const IFRAME_RE = /<iframe[^>]+src=["']([^"']+)/i;

export async function resolveHqpornerPage(pageUrl: string): Promise<StreamLink[]> {
  let iframe: string;
  try {
    const r = await fetchHoster(pageUrl, { headers: { 'User-Agent': DESKTOP_UA } }, 15000);
    if (!r.ok) return [];
    const wrapper = WRAPPER_RE.exec(await r.text());
    const m = wrapper ? IFRAME_RE.exec(wrapper[1]) : null;
    if (!m) return [];
    iframe = m[1].trim();
  } catch {
    return [];
  }
  if (iframe.startsWith('//')) iframe = `https:${iframe}`;
  else if (iframe.startsWith('/')) iframe = `https://hqporner.com${iframe}`;
  return MYDADDY_EMBED_RE.test(iframe) ? resolveMydaddyEmbed(iframe, PAGE_REFERER) : [];
}
