/**
 * RedGifs nieosiagalny z tego polaczenia (zgloszenie b62f9a8c, 2026-11-01).
 *
 * Wideo i miniatury klipow ida z media.redgifs.com wprost do telefonu, bez naszego serwera.
 * RedGifs blokuje stany USA z prawem weryfikacji wieku (ok. polowa stanow), czesc operatorow
 * i filtrow Wi-Fi tez. Wtedy Edge byl czarny, a strona tworcy miala puste kafelki, bez slowa
 * wyjasnienia. W 7 dni 31 z 1190 urzadzen mialo w Edge same bledy i zero odtworzen.
 */
import { MaterialCommunityIcons } from '@expo/vector-icons';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { fonts, theme } from '../../theme';

/**
 * Blad polaczenia, nie samego klipu: DNS, TLS, zerwane albo nienawiazane polaczenie,
 * 'stall' (12 s bez obrazu). Skasowany klip (403/404/410) i blad dekodera sie nie licza.
 */
export function clipUnreachable(reason: string): boolean {
  if (reason === 'stall') return true;
  return /UnknownHost|Unable to resolve|SSL|Trust anchor|CertPath|ConnectException|Failed to connect|Connection reset|ECONN|SocketTimeout|timed? ?out/i.test(
    reason,
  );
}

/** Po tylu roznych klipach z rzedu bez zadnego odtworzenia pokazujemy karte. */
export const UNREACHABLE_AFTER = 2;

const TITLE = "Can't reach RedGifs";
const BODY =
  'Clips load straight from RedGifs, and this connection is not getting through. RedGifs blocks some US states and countries, and some carriers and Wi-Fi filters block it too. Try another network or a VPN.';

/** Karta na srodku pagera klipow (Edge i odtwarzacz na stronie tworcy). */
export function ClipsUnreachableCard({ onRetry }: { onRetry: () => void }) {
  return (
    <View style={styles.wrap} pointerEvents="box-none">
      <View style={styles.card}>
        <MaterialCommunityIcons name="wifi-off" size={30} color={theme.accentText} />
        <Text style={styles.title}>{TITLE}</Text>
        <Text style={styles.body}>{BODY}</Text>
        <Pressable style={styles.btn} onPress={onRetry} accessibilityRole="button">
          <Text style={styles.btnText}>Try again</Text>
        </Pressable>
      </View>
    </View>
  );
}

/** Pasek nad siatka klipow, gdy miniatury nie chca sie wczytac. */
export function ClipsUnreachableNote() {
  return (
    <View style={styles.note}>
      <MaterialCommunityIcons name="wifi-off" size={18} color={theme.accentText} />
      <View style={{ flex: 1 }}>
        <Text style={styles.noteTitle}>{TITLE}</Text>
        <Text style={styles.noteBody}>{BODY}</Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { ...StyleSheet.absoluteFillObject, alignItems: 'center', justifyContent: 'center', padding: 24 },
  card: {
    maxWidth: 360,
    alignItems: 'center',
    padding: 20,
    borderRadius: 16,
    backgroundColor: 'rgba(21,17,13,0.94)',
    borderWidth: 1,
    borderColor: theme.border,
  },
  title: { color: theme.fg, fontFamily: fonts.display, fontSize: 17, marginTop: 10 },
  // Akapity bez fontFamily: GeneralSans na Androidzie mierzy sie na mniej linii, niz rysuje,
  // i ostatnia linia wypadala (lib/tips.tsx, 2026-11-02).
  body: { color: theme.muted, fontSize: 14, lineHeight: 20, textAlign: 'center', marginTop: 8 },
  btn: { marginTop: 16, paddingVertical: 10, paddingHorizontal: 22, borderRadius: 10, backgroundColor: theme.accent },
  btnText: { color: theme.fg, fontFamily: fonts.display, fontSize: 14 },
  note: {
    flexDirection: 'row',
    gap: 10,
    padding: 12,
    marginBottom: 8,
    borderRadius: 12,
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: theme.border,
  },
  noteTitle: { color: theme.fg, fontFamily: fonts.display, fontSize: 14 },
  noteBody: { color: theme.muted, fontSize: 13, lineHeight: 18, marginTop: 2 },
});
