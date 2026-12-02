import { useInfiniteQuery } from '@tanstack/react-query';
import React from 'react';
import { ActivityIndicator, StyleSheet, Text } from 'react-native';
import { useClient } from '../ClientContext';
import { theme } from '../theme';
import type { ScenesListParams } from '../types';

/**
 * Lista scen z doładowywaniem stron: Scenes, serwis, performer, studio i tag.
 *
 * Performer, studio i tag brały wcześniej jedną stronę 200 scen i dalej nic, a ponad 200
 * scen ma 4192 performerów (2026-10-25). Scenes i serwis miały po kopii tej samej logiki.
 */
export function usePagedScenes(
  queryKey: readonly unknown[],
  params: Omit<ScenesListParams, 'page' | 'per_page'>,
  { perPage = 50, enabled = true }: { perPage?: number; enabled?: boolean } = {},
) {
  const client = useClient();
  const query = useInfiniteQuery({
    queryKey,
    enabled,
    queryFn: ({ pageParam }) => client.listScenes({ ...params, page: pageParam, per_page: perPage }),
    initialPageParam: 1,
    getNextPageParam: (lastPage) => {
      if (!lastPage) return undefined;
      // Paginuj po has_more (z fetcha per_page+1). `total` dla list filtrowanych bywa
      // ucięty ("1000+"), więc nie nadaje się do liczenia stron.
      const more = lastPage.has_more ?? lastPage.page * lastPage.per_page < lastPage.total;
      return more ? lastPage.page + 1 : undefined;
    },
  });
  const { data, hasNextPage, isFetchingNextPage, fetchNextPage } = query;
  // Dedup po id przy sklejaniu stron. OFFSET i ciągły ingest przesuwają kolejne strony,
  // więc ta sama scena wracała przy przewijaniu (report 304c9258). Zostaje pierwsze wystąpienie.
  const items = React.useMemo(() => {
    const flat = data?.pages.flatMap((p) => p.items) ?? [];
    const seen = new Set<string>();
    return flat.filter((s) => (seen.has(s.id) ? false : (seen.add(s.id), true)));
  }, [data?.pages]);
  // Listy z filtrem nie mają pełnego licznika: backend podaje dolną granicę z bieżącej
  // strony i "+", gdy jest dalej. Bierzemy ostatnią wczytaną stronę, żeby licznik rósł przy
  // przewijaniu (pierwsza strona dawała "50+" u performera z tysiącem scen).
  const last = data?.pages[data.pages.length - 1];
  const total = last?.total ?? 0;
  const loadMore = React.useCallback(() => {
    if (hasNextPage && !isFetchingNextPage) fetchNextPage();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);
  return {
    ...query,
    items,
    total,
    hiddenShort: data?.pages[0]?.hidden_short ?? 0,
    totalLabel: `${total}${last?.total_capped ? '+' : ''}`,
    loadMore,
  };
}

/** Stopka listy: kręciołek przy doładowaniu, na końcu "wczytane / razem". */
export function PagedFooter({
  list,
}: {
  list: { isFetchingNextPage: boolean; hasNextPage: boolean; items: unknown[]; totalLabel: string };
}) {
  if (list.isFetchingNextPage) {
    return <ActivityIndicator color={theme.muted} style={{ marginVertical: 18 }} />;
  }
  if (!list.hasNextPage && list.items.length > 0) {
    return <Text style={styles.done}>{`${list.items.length} / ${list.totalLabel}`}</Text>;
  }
  return null;
}

const styles = StyleSheet.create({
  done: { color: theme.muted, textAlign: 'center', marginTop: 24, fontSize: 14 },
});
