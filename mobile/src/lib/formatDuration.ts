/** Zegar: `1:05:09` albo `5:09` (odtwarzacz, rozdziały filmów, klipy). */
export function clock(sec: number): string {
  const total = Number.isFinite(sec) && sec > 0 ? Math.floor(sec) : 0;
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const ss = String(total % 60).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** Krótka etykieta na kafelku: `1h05` albo `42m`; null gdy długości brak. */
export function durationLabel(sec: number | null | undefined): string | null {
  if (!sec || sec <= 0) return null;
  return sec >= 3600
    ? `${Math.floor(sec / 3600)}h${String(Math.floor((sec % 3600) / 60)).padStart(2, '0')}`
    : `${Math.floor(sec / 60)}m`;
}
