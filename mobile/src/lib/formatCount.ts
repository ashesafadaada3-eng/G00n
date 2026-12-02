/**
 * Skracanie dużych liczników (user-request 2026-08-02: "jeśli jest 181 764, to napisać
 * 181k"). Popularne tagi mają setki tysięcy scen, a pełna liczba rozpycha chipy i nic
 * nie wnosi, przy tej skali liczy się rząd wielkości, nie dokładność.
 *
 * Do 999 pokazujemy dokładnie. Powyżej: 1,2k / 12k / 181k / 1,2M. Jedno miejsce po
 * przecinku tylko gdy liczba jest jednocyfrowa w swojej skali (1,2k ale już 12k),
 * żeby chip nie puchł. Separator dziesiętny przecinkiem, bo apka jest angielska tylko
 * z nazwy, a i tak czytają to ludzie z całego świata, kropka myliłaby się z tysiącami.
 */
export function formatCount(n: number | null | undefined): string {
  const v = typeof n === 'number' && isFinite(n) ? Math.max(0, Math.trunc(n)) : 0;
  if (v < 1000) return String(v);
  if (v < 1_000_000) {
    const k = v / 1000;
    return (k < 10 ? k.toFixed(1).replace(/\.0$/, '').replace('.', ',') : String(Math.round(k))) + 'k';
  }
  const m = v / 1_000_000;
  return (m < 10 ? m.toFixed(1).replace(/\.0$/, '').replace('.', ',') : String(Math.round(m))) + 'M';
}
