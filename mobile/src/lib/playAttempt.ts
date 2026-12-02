/**
 * Czas od tapniecia w zrodlo do pierwszej klatki (ranking zrodel, prosba Jana 16.11.2026).
 *
 * Player liczy ttff od wlasnego otwarcia, wiec gubil resolve przed nim (strona tuba, backend)
 * i kazda nieudana probe przed podmiana ekranu (proxy, WebView, ponowny resolve). Tu zegar
 * rusza przy tapnieciu w karte zrodla i stoi, gdy czekamy na uzytkownika (wybor jakosci albo
 * czesci). Klucz to scena i origin: obie wartosci jada w kazdej podmianie Playera, bo
 * telemetria i tak ich potrzebuje.
 *
 * Jedna proba naraz. Po pierwszym zgloszeniu (sukces albo ostateczny blad) proba sie konczy,
 * wiec zmiana jakosci czy powrot do tej samej sceny nie licza czasu ogladania.
 */

type Attempt = {
  key: string;
  tapAt: number;
  waitMs: number;
  waitFrom: number | null;
  hoster?: string;
};

let current: Attempt | null = null;

const keyOf = (sceneId: string | undefined, origin: string | undefined) => `${sceneId ?? ''}|${origin ?? ''}`;

function hostOf(url: string | null | undefined): string | undefined {
  try {
    return url ? new URL(url).hostname.replace(/^www\./, '') : undefined;
  } catch {
    return undefined;
  }
}

export function beginAttempt(sceneId: string, origin: string): void {
  current = { key: keyOf(sceneId, origin), tapAt: Date.now(), waitMs: 0, waitFrom: null };
}

/** Okno wyboru jakosci albo czesci: czas uzytkownika nie jest czasem hostera. */
export function pauseAttempt(): void {
  if (current && current.waitFrom === null) current.waitFrom = Date.now();
}

export function resumeAttempt(): void {
  if (current && current.waitFrom !== null) {
    current.waitMs += Date.now() - current.waitFrom;
    current.waitFrom = null;
  }
}

/** Odtwarzanie idzie przez embed hostera (playmogo, mixdrop...), origin tuba go nie mowi. */
export function noteAttemptHoster(sceneId: string | undefined, origin: string | undefined, url: string | undefined): void {
  const host = hostOf(url);
  if (current && host && current.key === keyOf(sceneId, origin) && !current.hoster) current.hoster = host;
}

/** Przejscie na nastepny hoster tej samej strony: wynik proby liczy sie dla nowego hosta. */
export function switchAttemptHoster(sceneId: string | undefined, origin: string | undefined, url: string): void {
  const host = hostOf(url);
  if (current && host && current.key === keyOf(sceneId, origin)) current.hoster = host;
}

/** Pola do pingu telemetrii; konczy probe. Inna scena albo origin: nic (start spoza karty). */
export function finishAttempt(
  sceneId: string | undefined,
  origin: string | undefined,
): { total_ms?: number; hoster?: string } {
  if (!current || current.key !== keyOf(sceneId, origin)) return {};
  resumeAttempt();
  const total = Date.now() - current.tapAt - current.waitMs;
  const out = { total_ms: total >= 0 && total <= 600_000 ? total : undefined, hoster: current.hoster };
  current = null;
  return out;
}

/** Ile trwa biezaca proba (bez czasu w wyborze jakosci), bez jej konczenia. WebView zapisuje
 *  tak chwile, w ktorej film ruszyl w stronie, a zglasza ja dopiero przy wyjsciu. */
export function peekAttemptMs(sceneId: string | undefined, origin: string | undefined): number | undefined {
  if (!current || current.key !== keyOf(sceneId, origin)) return undefined;
  const waiting = current.waitFrom !== null ? Date.now() - current.waitFrom : 0;
  const ms = Date.now() - current.tapAt - current.waitMs - waiting;
  return ms >= 0 && ms <= 600_000 ? ms : undefined;
}

/** Proba przerwana bez odtwarzania (anulowany wybor jakosci, blad resolve, wyjscie). */
export function dropAttempt(): void {
  current = null;
}
