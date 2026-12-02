// Ustawienia Edge (dzwiek, AutoSwipe, onboarding) w jednym miejscu: czyta je Edge i profil
// tworcy, zeby klip otwarty z profilu gral z tym samym dzwiekiem co feed (2026-10-21).
import { usePersistedState } from './persistedState';

export interface SwipePrefs {
  soundOn: boolean;
  autoSwipeSec: number;
  onboarded: boolean;
  /** Filtr Edge: tylko klipy z tymi tagami (pusto = caly feed). Starsze zapisy go nie maja. */
  filterTags?: string[];
}

export const DEFAULT_SWIPE_PREFS: SwipePrefs = { soundOn: false, autoSwipeSec: 0, onboarded: false, filterTags: [] };

export function useSwipePrefs() {
  return usePersistedState<SwipePrefs>('swipe_prefs', DEFAULT_SWIPE_PREFS);
}
