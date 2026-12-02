import * as React from 'react';

import type { ClipFeedItem } from '../../types';

/**
 * Lajki klipow na ekranie (Edge i profil tworcy): zmiana zrobiona tutaj albo `is_favorite`
 * z serwera. Wczesniej Edge patrzyl tylko na lokalny zbior, wiec klip polubiony wczesniej
 * mial pelne serce, a tapniecie wysylalo drugi "like" zamiast "unlike"; profil tworcy
 * odwrotnie, po "unlike" serce zostawalo. Odczyt przez ref, nie z domkniecia: dwa szybkie
 * tapniecia przed ponownym renderem dawaly dwa razy to samo zdarzenie (przeglad kodu
 * 12.11.2026; w 7 dni 118 par urzadzenie i klip z powtorzonym "like").
 */
export function useClipLikes() {
  const [changes, setChanges] = React.useState<ReadonlyMap<string, boolean>>(() => new Map());
  const ref = React.useRef(changes);

  const isLiked = React.useCallback(
    (item: ClipFeedItem) => changes.get(item.clip.id) ?? Boolean(item.clip.is_favorite),
    [changes],
  );

  /** Przelacza lajk i zwraca nowy stan (true = polubiony). */
  const toggle = React.useCallback((item: ClipFeedItem): boolean => {
    const id = item.clip.id;
    const next = !(ref.current.get(id) ?? Boolean(item.clip.is_favorite));
    const m = new Map(ref.current);
    m.set(id, next);
    ref.current = m;
    setChanges(m);
    return next;
  }, []);

  return { isLiked, toggle };
}
