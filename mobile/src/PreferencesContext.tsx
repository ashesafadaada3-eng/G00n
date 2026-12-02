import React, { createContext, useContext, useEffect, useState } from 'react';

import {
  DEFAULT_TILE_STYLE,
  DefaultQuality,
  TileStyle,
  VideoBuffer,
  VideoFit,
  getAutoRotate,
  getAutoplayNext,
  getDefaultQuality,
  getDoubleTapSeekSec,
  getGridColumns,
  getHiddenTabs,
  getTapToPlay,
  getTileStyle,
  getVideoBuffer,
  getVideoFit,
  setAutoRotate as persistAutoRotate,
  setAutoplayNext as persistAutoplayNext,
  setDefaultQuality as persistDefaultQuality,
  setDoubleTapSeekSec as persistDoubleTapSeekSec,
  setGridColumns as persistGridColumns,
  setHiddenTabs as persistHiddenTabs,
  setTapToPlay as persistTapToPlay,
  setTileStyle as persistTileStyle,
  setVideoBuffer as persistVideoBuffer,
  setVideoFit as persistVideoFit,
} from './storage';

/**
 * Globalne preferencje UI. Ładowane raz przy montażu z SecureStore (async) i dalej
 * trzymane synchronicznie w state, żeby ekrany czytały wartość w renderze bez await.
 */
interface Prefs {
  gridColumns: number;
  setGridColumns: (n: number) => void;
  defaultQuality: DefaultQuality;
  setDefaultQuality: (q: DefaultQuality) => void;
  autoRotate: boolean;
  setAutoRotate: (on: boolean) => void;
  doubleTapSeekSec: number;
  setDoubleTapSeekSec: (sec: number) => void;
  videoFit: VideoFit;
  setVideoFit: (fit: VideoFit) => void;
  autoplayNext: boolean;
  setAutoplayNext: (on: boolean) => void;
  videoBuffer: VideoBuffer;
  setVideoBuffer: (b: VideoBuffer) => void;
  /** Stukniecie kafelka od razu odtwarza zamiast otwierac szczegoly. */
  tapToPlay: boolean;
  setTapToPlay: (on: boolean) => void;
  tileStyle: TileStyle;
  /** Zmienia tylko podane pola; bez argumentu wraca do domyslnego wygladu. */
  setTileStyle: (patch?: Partial<TileStyle>) => void;
  /** Schowane zakladki dolnego paska (nazwy z lib/tabs.ts). */
  hiddenTabs: string[];
  setTabHidden: (tab: string, hidden: boolean) => void;
}

const Ctx = createContext<Prefs | null>(null);

export function PreferencesProvider({ children }: { children: React.ReactNode }) {
  const [gridColumns, setCols] = useState(2);
  const [defaultQuality, setQuality] = useState<DefaultQuality>('auto');
  const [autoRotate, setRotate] = useState(true);
  const [doubleTapSeekSec, setDoubleTap] = useState(15);
  const [videoFit, setFit] = useState<VideoFit>('contain');
  const [autoplayNext, setAutoplay] = useState(true);
  const [videoBuffer, setBuffer] = useState<VideoBuffer>('standard');
  const [tileStyle, setTile] = useState<TileStyle>(DEFAULT_TILE_STYLE);
  const [tapToPlay, setTap] = useState(false);
  const [hiddenTabs, setHidden] = useState<string[]>([]);

  useEffect(() => {
    getGridColumns()
      .then(setCols)
      .catch(() => {});
    getDefaultQuality()
      .then(setQuality)
      .catch(() => {});
    getAutoRotate()
      .then(setRotate)
      .catch(() => {});
    getDoubleTapSeekSec()
      .then(setDoubleTap)
      .catch(() => {});
    getVideoFit()
      .then(setFit)
      .catch(() => {});
    getAutoplayNext()
      .then(setAutoplay)
      .catch(() => {});
    getVideoBuffer()
      .then(setBuffer)
      .catch(() => {});
    getTileStyle()
      .then(setTile)
      .catch(() => {});
    getTapToPlay()
      .then(setTap)
      .catch(() => {});
    getHiddenTabs()
      .then(setHidden)
      .catch(() => {});
  }, []);

  const setGridColumns = (n: number) => {
    setCols(n);
    persistGridColumns(n).catch(() => {});
  };

  const setDefaultQuality = (q: DefaultQuality) => {
    setQuality(q);
    persistDefaultQuality(q).catch(() => {});
  };

  const setAutoRotate = (on: boolean) => {
    setRotate(on);
    persistAutoRotate(on).catch(() => {});
  };

  const setDoubleTapSeekSec = (sec: number) => {
    setDoubleTap(sec);
    persistDoubleTapSeekSec(sec).catch(() => {});
  };

  const setVideoFit = (fit: VideoFit) => {
    setFit(fit);
    persistVideoFit(fit).catch(() => {});
  };

  const setAutoplayNext = (on: boolean) => {
    setAutoplay(on);
    persistAutoplayNext(on).catch(() => {});
  };

  const setVideoBuffer = (b: VideoBuffer) => {
    setBuffer(b);
    persistVideoBuffer(b).catch(() => {});
  };

  const setTapToPlay = (on: boolean) => {
    setTap(on);
    persistTapToPlay(on).catch(() => {});
  };

  const setTabHidden = (tab: string, hidden: boolean) => {
    setHidden((prev) => {
      const next = hidden ? [...prev.filter((t) => t !== tab), tab] : prev.filter((t) => t !== tab);
      persistHiddenTabs(next).catch(() => {});
      return next;
    });
  };

  const setTileStyle = (patch?: Partial<TileStyle>) => {
    setTile((prev) => {
      const next = patch ? { ...prev, ...patch } : DEFAULT_TILE_STYLE;
      persistTileStyle(next).catch(() => {});
      return next;
    });
  };

  return (
    <Ctx.Provider
      value={{
        gridColumns,
        setGridColumns,
        defaultQuality,
        setDefaultQuality,
        autoRotate,
        setAutoRotate,
        doubleTapSeekSec,
        setDoubleTapSeekSec,
        videoFit,
        setVideoFit,
        autoplayNext,
        setAutoplayNext,
        videoBuffer,
        setVideoBuffer,
        tileStyle,
        setTileStyle,
        tapToPlay,
        setTapToPlay,
        hiddenTabs,
        setTabHidden,
      }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function usePreferences(): Prefs {
  const c = useContext(Ctx);
  if (!c) throw new Error('usePreferences outside PreferencesProvider');
  return c;
}
