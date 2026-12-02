/**
 * Zakladki dolnego paska. Scenes zostaje zawsze, reszte mozna schowac w ustawieniach
 * (zgloszenie 37eef4f1, 27.11.2026).
 */
export type TopTab = 'Scenes' | 'Edge' | 'Movies' | 'Comics' | 'Sites' | 'JAV' | 'Anime';

export const TABS: TopTab[] = ['Scenes', 'Edge', 'Movies', 'Comics', 'Sites', 'JAV', 'Anime'];

export const OPTIONAL_TABS: TopTab[] = TABS.filter((t) => t !== 'Scenes');

export function visibleTabs(hidden: readonly string[]): TopTab[] {
  return TABS.filter((t) => t === 'Scenes' || !hidden.includes(t));
}
