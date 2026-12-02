/**
 * Watch later (zgloszenie cbbd8835, 24.11.2026): wspolne dodawanie i zdejmowanie z listy dla
 * ekranu sceny, ekranu filmu, menu przytrzymania kafelka i samej listy. Po zmianie
 * odswiezamy liste i szczegoly tej pozycji (flaga is_watch_later przy ikonie zegara).
 */
import { useQueryClient } from '@tanstack/react-query';
import React from 'react';
import { Alert, ToastAndroid } from 'react-native';

import { useClient } from '../ClientContext';

export type WatchLaterKind = 'scene' | 'movie';

export const WATCH_LATER_KEY = ['watch-later'] as const;

export function useSetWatchLater() {
  const client = useClient();
  const queryClient = useQueryClient();
  return React.useCallback(
    async (kind: WatchLaterKind, id: string, saved: boolean, opts: { toast?: boolean } = {}) => {
      try {
        await client.setWatchLater(kind, id, saved);
      } catch (e) {
        Alert.alert('Watch later', e instanceof Error ? e.message : String(e));
        return false;
      }
      queryClient.invalidateQueries({ queryKey: WATCH_LATER_KEY });
      queryClient.invalidateQueries({ queryKey: [kind, id] });
      if (opts.toast) {
        ToastAndroid.show(saved ? 'Saved to Watch later' : 'Removed from Watch later', ToastAndroid.SHORT);
      }
      return true;
    },
    [client, queryClient],
  );
}
