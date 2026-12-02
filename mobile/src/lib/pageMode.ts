/**
 * Zrodla grane "w stronie" na tym urzadzeniu: WebView gra sam, bez wyciagania adresu do
 * ExoPlayera.
 *
 * Po co: porndoe podpisuje link pod adres, z ktorego przyszlo zapytanie. Na czesci sieci
 * (2026-10-12: 59 urzadzen, zawsze 403, 0 sukcesow) link pobrany na telefonie nie gra
 * w ExoPlayerze. Prawdopodobna przyczyna to rozjazd IPv4/IPv6: z porndoe.com telefon laczy sie przez
 * IPv6, z ich CDN przez IPv4 (albo odwrotnie). Na emulatorze z IPv6 przez 6to4 to samo trafia
 * Chromium, wiec strona tez nie jest pewniakiem: jest zapasem po 403 i dopiero gdy film
 * w stronie faktycznie ruszy, kolejne odtworzenia tego zrodla ida od razu do strony.
 * Po 7 dniach od tego sukcesu znowu probujemy natywnie (siec moze sie zmienic).
 * Telemetria: via='page' (success albo error page_no_play) w playback_events.
 */
import * as SecureStore from 'expo-secure-store';

const KEY = 'goon.page_mode_origins';
const TTL_MS = 7 * 24 * 3600 * 1000;

/** Zrodla, ktore po padnietym odtwarzaczu przechodza do grania w stronie. */
export const PAGE_MODE_ORIGINS = ['tube:porndoecom'];

let _cache: Record<string, number> | null = null;

async function load(): Promise<Record<string, number>> {
  if (_cache) return _cache;
  try {
    const raw = await SecureStore.getItemAsync(KEY);
    _cache = raw ? (JSON.parse(raw) as Record<string, number>) : {};
  } catch {
    _cache = {};
  }
  return _cache;
}

export async function prefersPageMode(origin: string): Promise<boolean> {
  if (!PAGE_MODE_ORIGINS.includes(origin)) return false;
  const m = await load();
  const at = m[origin];
  return !!at && Date.now() - at < TTL_MS;
}

export async function rememberPageMode(origin: string): Promise<void> {
  const m = await load();
  m[origin] = Date.now();
  try {
    await SecureStore.setItemAsync(KEY, JSON.stringify(m));
  } catch {
    // zostaje w pamieci do konca sesji
  }
}
