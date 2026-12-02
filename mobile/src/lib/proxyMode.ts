/**
 * Zrodla grane na tym urzadzeniu od razu przez nasze proxy, bez proby bezposredniej.
 *
 * Po co: sxyprn wiaze link z adresem, ktory pobral strone. Na czesci sieci (22.11.2026: 127
 * urzadzen z co najmniej 5 odtworzeniami, prawie zawsze; 249 nigdy) link rozwiazany na telefonie
 * nie gra w ExoPlayerze, pewnie przez rozjazd IPv4/IPv6 jak przy porndoe (lib/pageMode.ts).
 * Telefon probowal wtedy po kolei: link bezposredni, ponowne rozwiazanie na telefonie, dopiero
 * proxy z serwera (via 'proxy-re'). Mediana startu 6,8 s zamiast 3,0 s, co trzecie odtworzenie
 * sxyprn. Po pierwszym takim ratunku kolejne odtworzenia ida od razu przez proxy (via
 * 'proxy-mem'). Po 3 dniach od ratunku znowu probujemy bezposrednio (siec moze sie zmienic).
 *
 * eporner (22.11.2026, ten sam wzorzec): 63 urzadzenia prawie zawsze przez proxy-re (1321 z 1352
 * odtworzen), 400 nigdy; mediana 9,4 s, p90 37 s, 18% odtworzen eporner. Czesc sieci blokuje
 * albo nulluje DNS-em vid-*.eporner.com, wiec bezposrednio nie zagra nawet swiezy link.
 */
import * as SecureStore from 'expo-secure-store';

const KEY = 'goon.proxy_mode_origins';
const TTL_MS = 3 * 24 * 3600 * 1000;

/** Zrodla, dla ktorych zapamietujemy "na tym telefonie tylko przez proxy". */
export const PROXY_MODE_ORIGINS = ['tube:sxyprncom', 'tube:epornercom'];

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

export async function prefersProxyMode(origin: string): Promise<boolean> {
  if (!PROXY_MODE_ORIGINS.includes(origin)) return false;
  const m = await load();
  const at = m[origin];
  return !!at && Date.now() - at < TTL_MS;
}

export async function rememberProxyMode(origin: string): Promise<void> {
  if (!PROXY_MODE_ORIGINS.includes(origin)) return;
  const m = await load();
  m[origin] = Date.now();
  try {
    await SecureStore.setItemAsync(KEY, JSON.stringify(m));
  } catch {
    // zostaje w pamieci do konca sesji
  }
}
