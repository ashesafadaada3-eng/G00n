/**
 * Wyglad kafelkow scen z podgladem na zywo (2026-11-02, wzor z MyPGallery "Poster Layout").
 *
 * Podglad to prawdziwe SceneTile z tymi samymi ustawieniami co listy, wiec pokazuje
 * dokladnie to, co bedzie na ekranie Scenes. Sceny bierzemy z pamieci podrecznej list
 * (react-query, klucz 'scenes'), zeby byly prawdziwe miniatury; gdy lista jeszcze nie
 * byla otwierana, zostaja dwie atrapy bez obrazka. Podglad nie reaguje na dotyk.
 *
 * Otwierany z Ustawien (sekcja Tiles) i z menu More na liscie scen.
 */
import { useQueryClient, type InfiniteData } from '@tanstack/react-query';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { usePreferences } from '../PreferencesContext';
import { DEFAULT_TILE_STYLE, type TileStyle, type TileTitle } from '../storage';
import { fonts, theme } from '../theme';
import type { SceneListOut, SceneOut } from '../types';
import { BottomSheet, SegmentTabs } from '../ui';
import { SceneTile } from './SceneTile';

const SAMPLE: SceneOut[] = [
  {
    id: 'preview-1',
    title: 'Sample scene with a long title that needs two lines',
    duration_sec: 2460,
    max_quality_p: 1080,
    studio: { id: 'preview', name: 'Studio' } as SceneOut['studio'],
    performers: [],
    tags: [],
    external_refs: [],
    playback_sources: [{ origin: 'tube:xvideoscom' } as SceneOut['playback_sources'][number]],
    is_favorite: true,
  },
  {
    id: 'preview-2',
    title: 'Another scene',
    duration_sec: 1860,
    performers: [],
    tags: [],
    external_refs: [],
    playback_sources: [{ origin: 'tube:eporner' } as SceneOut['playback_sources'][number]],
  },
  {
    id: 'preview-3',
    title: 'Third scene',
    duration_sec: 960,
    performers: [],
    tags: [],
    external_refs: [],
    playback_sources: [{ origin: 'tube:hqpornercom' } as SceneOut['playback_sources'][number]],
  },
];

/** Pierwsze sceny z miniatura z dowolnej wczytanej listy scen; inaczej atrapy. Liczone przy
 *  kazdym otwarciu: arkusz jest zamontowany razem z ekranem, zanim lista sie wczyta. */
function usePreviewScenes(visible: boolean): SceneOut[] {
  const queryClient = useQueryClient();
  return React.useMemo(() => {
    const out: SceneOut[] = [];
    for (const [, data] of queryClient.getQueriesData<InfiniteData<SceneListOut>>({ queryKey: ['scenes'] })) {
      for (const page of data?.pages ?? []) {
        for (const s of page?.items ?? []) {
          if (out.length < 3 && s.playback_sources.some((p) => p.thumbnail_url)) out.push(s);
        }
      }
      if (out.length >= 3) break;
    }
    return out.length >= 3 ? out : SAMPLE;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, visible]);
}

const COLUMN_TABS = [
  { key: '1', label: '1 per row' },
  { key: '2', label: '2 per row' },
  { key: '3', label: '3 per row' },
];
const RADIUS_TABS = [
  { key: '0', label: 'Square' },
  { key: '6', label: 'Soft' },
  { key: '14', label: 'Round' },
];
const TITLE_TABS: { key: TileTitle; label: string }[] = [
  { key: 'below', label: 'Below' },
  { key: 'over', label: 'On image' },
  { key: 'off', label: 'Hidden' },
];
const BADGES: { key: keyof Pick<TileStyle, 'duration' | 'quality' | 'site' | 'playButton'>; label: string }[] = [
  { key: 'duration', label: 'Length' },
  { key: 'quality', label: 'Quality' },
  { key: 'site', label: 'Site name' },
  { key: 'playButton', label: 'Play button' },
];

export function TileLayoutSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const { gridColumns, setGridColumns, tileStyle, setTileStyle } = usePreferences();
  const scenes = usePreviewScenes(visible);
  const isDefault =
    gridColumns === 2 && (Object.keys(DEFAULT_TILE_STYLE) as (keyof TileStyle)[]).every((k) => tileStyle[k] === DEFAULT_TILE_STYLE[k]);

  return (
    <BottomSheet
      visible={visible}
      onRequestClose={onClose}
      title="Tile layout"
      headerRight={
        isDefault ? null : (
          <Pressable
            hitSlop={8}
            onPress={() => {
              setGridColumns(2);
              setTileStyle();
            }}
            accessibilityRole="button"
          >
            <Text style={styles.reset}>Reset</Text>
          </Pressable>
        )
      }
    >
      {/* Ten sam rzad co na liscie: tyle kafelkow, ile kolumn. */}
      <View style={styles.preview} pointerEvents="none">
        {scenes.slice(0, gridColumns).map((s) => (
          <SceneTile key={s.id} scene={s} />
        ))}
      </View>

      <Text style={styles.label}>Columns</Text>
      <SegmentTabs tabs={COLUMN_TABS} value={String(gridColumns)} onChange={(k) => setGridColumns(Number(k))} />

      <Text style={styles.label}>Corners</Text>
      <SegmentTabs
        tabs={RADIUS_TABS}
        value={String(tileStyle.radius)}
        onChange={(k) => setTileStyle({ radius: Number(k) })}
      />

      <Text style={styles.label}>Title</Text>
      <SegmentTabs tabs={TITLE_TABS} value={tileStyle.title} onChange={(k) => setTileStyle({ title: k })} />

      <Text style={styles.label}>On the tile</Text>
      <View style={styles.chips}>
        {BADGES.filter((b) => b.key !== 'site' || tileStyle.title !== 'off').map((b) => {
          const on = tileStyle[b.key];
          return (
            <Pressable
              key={b.key}
              onPress={() => setTileStyle({ [b.key]: !on })}
              accessibilityRole="switch"
              accessibilityState={{ checked: on }}
              style={[styles.chip, on && styles.chipOn]}
            >
              <Text style={[styles.chipText, on && styles.chipTextOn]}>
                {on ? '✓ ' : ''}
                {b.label}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  preview: {
    flexDirection: 'row',
    gap: 10,
    padding: 12,
    // Dol daje sam kafelek (marginBottom), inaczej odstep pod podgladem bylby podwojny.
    paddingBottom: 0,
    marginBottom: 4,
    borderRadius: 12,
    backgroundColor: theme.bg,
    borderWidth: 1,
    borderColor: theme.border,
  },
  label: {
    color: theme.muted,
    fontSize: 12,
    fontFamily: fonts.medium,
    letterSpacing: 0.4,
    textTransform: 'uppercase',
    marginTop: 16,
    marginBottom: 8,
  },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: theme.border,
    backgroundColor: theme.card,
  },
  chipOn: { backgroundColor: theme.accent, borderColor: theme.accent },
  chipText: { color: theme.muted, fontSize: 14, fontFamily: fonts.medium },
  chipTextOn: { color: theme.fg },
  reset: { color: theme.accentText, fontSize: 14, fontFamily: fonts.medium },
});
