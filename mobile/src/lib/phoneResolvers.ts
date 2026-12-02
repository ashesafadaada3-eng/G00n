/**
 * Tuby, których adres wideo wiąże się z IP pobierającego stronę (audit 2026-06-11):
 * backend resolwowałby z IP serwera i telefon dostawałby 403 albo pusty plik, więc stronę
 * pobiera telefon. Ta sama mapa służy do pierwszego resolve (SceneDetail) i do ponownego
 * po błędzie odtwarzania (Player). Pusty wynik = spadamy na backend.
 */
import type { StreamLink } from '../types';
import { resolveEpornerPage } from './epornerResolver';
import { resolveFpoxxxPage } from './fpoxxxResolver';
import { resolveRule34Page } from './getfileResolver';
import { resolveHqpornerPage } from './hqpornerResolver';
import { resolvePorndoePage } from './porndoeResolver';
import { resolvePornoflixPage } from './pornoflixResolver';
import { resolvePornxpPage } from './pornxpResolver';
import { resolveSxyprnPage } from './sxyprnResolver';
import { resolveVoePage } from './voeResolver';

export const PHONE_RESOLVERS: Record<string, (pageUrl: string) => Promise<StreamLink[]>> = {
  'tube:sxyprncom': resolveSxyprnPage,
  'tube:epornercom': resolveEpornerPage,
  'tube:fpoxxx': resolveFpoxxxPage,
  'tube:pornxpph': resolvePornxpPage,
  'tube:porndoecom': resolvePorndoePage,
  'tube:rule34video': resolveRule34Page,
  'tube:pornoflixcom': resolvePornoflixPage,
  'tube:hqpornercom': resolveHqpornerPage,
};

/**
 * Resolver na telefonie dla źródła sceny albo filmu. Filmy mają origin `<serwis>:<hoster>`,
 * więc VOE łapiemy po hosterze: token CDN wiąże się z /16 IP, które pobrało embed, i z VPS
 * telefon dostawał 403, a całe wideo szło przez serwer. Z VOE bierzemy tylko pierwszy link:
 * kolejne to zapasowe pliki bez jakości, nie inne jakości do wyboru.
 */
export function phoneResolverFor(origin: string): ((pageUrl: string) => Promise<StreamLink[]>) | null {
  if (origin in PHONE_RESOLVERS) return PHONE_RESOLVERS[origin];
  if (origin.endsWith(':voe')) return async (url) => (await resolveVoePage(url)).slice(0, 1);
  return null;
}
