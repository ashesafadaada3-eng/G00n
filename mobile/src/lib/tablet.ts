/**
 * Tablety i telewizory: obrot calej aplikacji zamiast pionu na sztywno.
 *
 * MainActivity ma w manifescie screenOrientation="portrait", wiec na tablecie trzymanym w
 * poziomie aplikacja byla waskim pionowym paskiem posrodku ekranu (zgloszenie 923df1ae,
 * Samsung SM-X400). Do tego odtwarzacz zwalnial blokade pionu i okno rozszerzalo sie z paska
 * na caly ekran. Zmienial sie wtedy najmniejszy wymiar ekranu, ktorego aktywnosc w APK 0.4.2
 * nie obsluguje sama (brak smallestScreenSize w configChanges), wiec Android tworzyl ja od nowa
 * i odtwarzacz byl zwalniany po 2 sekundach: "w poziomie film nie gra" (zgloszenie e78a1194,
 * Xiaomi Pad 7; odtworzone na emulatorze Pixel Tablet, w logu "relaunch" i Release ExoPlayera).
 *
 * Odblokowujemy obrot raz, przy starcie aplikacji, kiedy nic jeszcze nie gra (zostaje jedno
 * przebudowanie aktywnosci na starcie). Odtwarzacz na tablecie potem niczego nie przestawia,
 * a zwykly obrot nie zmienia najmniejszego wymiaru, wiec film gra dalej (sprawdzone na APK
 * 0.4.2). Blokade obrotu z ustawien Androida system respektuje (UNSPECIFIED). Manifest ma juz
 * smallestScreenSize w configChanges; dojdzie z nastepnym APK i zdejmie tez to przebudowanie
 * na starcie oraz przy dzieleniu ekranu.
 *
 * Telewizor (zgloszenia 25952e61 Fire TV i 0ffc032c, 2026-10-27): MainActivity nie blokuje
 * tam pionu, ale odtwarzacz przy wyjsciu zakladal blokade jak na telefonie, bo telewizor 1080p
 * ma ok. 540 dp krotszego boku, ponizej progu tabletu. Caly interfejs obracal sie wtedy do
 * pionu. O blokadzie decyduje aktywnosc (MainActivity.kt: tryb TV albo leanback, APK 0.4.0-0.4.2
 * osobna TvMainActivity bez orientacji), wiec przy starcie czytamy jej decyzje, zanim JS
 * cokolwiek przestawi. Platform.isTV wystarcza, zanim odczyt wroci.
 */
import { Dimensions, Platform } from 'react-native';
import * as ScreenOrientation from 'expo-screen-orientation';

/** Krotszy bok ekranu >= 600 dp, typowa granica tabletu na Androidzie. */
export const IS_TABLET = (() => {
  const { width, height } = Dimensions.get('screen');
  return Math.min(width, height) >= 600;
})();

let freeRotation = IS_TABLET || Platform.isTV;

/** Aplikacja obraca sie swobodnie (tablet, telewizor), odtwarzacz nie wraca do pionu. */
export function isFreeRotation(): boolean {
  return freeRotation;
}

/** Raz przy starcie aplikacji. */
export function initOrientation(): void {
  if (IS_TABLET) {
    ScreenOrientation.unlockAsync().catch(() => {});
    return;
  }
  const { PORTRAIT, PORTRAIT_UP, PORTRAIT_DOWN } = ScreenOrientation.OrientationLock;
  ScreenOrientation.getOrientationLockAsync()
    .then((lock) => {
      if (lock !== PORTRAIT && lock !== PORTRAIT_UP && lock !== PORTRAIT_DOWN) freeRotation = true;
    })
    .catch(() => {});
}
