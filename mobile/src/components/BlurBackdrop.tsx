/**
 * Rozmyta miniatura albo okladka jako tlo gornej czesci ekranu szczegolow (2026-11-02, wzor
 * z MyPGallery). Wstaw jako pierwsze dziecko ScrollView: lezy absolutnie u gory tresci,
 * przewija sie z nia i w dolnej czesci przechodzi w zwykle tlo, wiec sekcje nizej sa na
 * jednolitym tle jak dotad. Przyciemnienie, zeby szare podpisy mialy kontrast na jasnych
 * obrazkach. Na Androidzie expo-image przycina promien do 25 i pomniejsza 4x, wiec to tanie.
 * Uzywaja: SceneDetailScreen (miniatura), MovieDetailScreen (okladka).
 */
import { Image } from 'expo-image';
import { LinearGradient } from 'expo-linear-gradient';
import React from 'react';
import { StyleSheet, View } from 'react-native';

import { theme } from '../theme';

/**
 * `clearTop`: do tej wysokosci (dp) tlo jest wyrazne, zaraz pod nia prawie tak ciemne jak
 * zwykle. Czerwien akcentu ma luminancje ok. 0,19, a rozmyta jasna miniatura po
 * przyciemnieniu daje szarosc ok. 126, wiec kontrast czerwonego napisu spadal do ok. 1,1
 * (zgloszenie ed1eea00, 2026-11-09: "names of the performers are barely readable"). Bez
 * `clearTop` przejscie jak dotad, od 35% wysokosci.
 */
export function BlurBackdrop({ url, height, clearTop }: { url: string; height: number; clearTop?: number }) {
  const fade = clearTop
    ? {
        colors: ['transparent', 'rgba(21,17,13,0.85)', theme.bg] as const,
        locations: [
          Math.max(0, (clearTop - 8) / height),
          Math.min(0.98, (clearTop + 14) / height),
          1,
        ] as const,
      }
    : { colors: ['transparent', theme.bg] as const, locations: [0.35, 1] as const };
  return (
    <View style={[styles.backdrop, { height }]} pointerEvents="none">
      <Image source={{ uri: url }} style={StyleSheet.absoluteFill} contentFit="cover" blurRadius={25} transition={300} />
      <View style={[StyleSheet.absoluteFill, styles.tint]} />
      <LinearGradient colors={fade.colors} locations={fade.locations} style={StyleSheet.absoluteFill} />
    </View>
  );
}

const styles = StyleSheet.create({
  backdrop: { position: 'absolute', top: 0, left: 0, right: 0, overflow: 'hidden' },
  // 0,4 bylo za malo na jasnych miniaturach (podpisy i pigulki osob ginely, 2026-11-09).
  tint: { backgroundColor: 'rgba(21,17,13,0.55)' },
});
