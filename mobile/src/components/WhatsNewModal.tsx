/**
 * "What's new" popup, pojawia się raz po dociągnięciu OTA (bundle ma nowszy changelog
 * niż ostatnio widziany). Self-contained: czyta CHANGELOG (bundlowany) + lastSeen ze
 * SecureStore. Po zamknięciu zapisuje najnowszy id, więc nie pokazuje się ponownie aż
 * do kolejnej aktualizacji. Montowany raz, nad nawigacją (App.tsx).
 */
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import {
  NEWEST_CHANGELOG_ID,
  unseenEntries,
  type ChangelogEntry,
} from '../changelog';
import { emitWhatsNewClosed, setPopupOpen } from '../lib/popupBus';
import { getLastSeenChangelog, getOnboardingSeen, setLastSeenChangelog } from '../storage';
import { theme } from '../theme';
import { Dialog } from '../ui';

export function WhatsNewModal() {
  const [entries, setEntries] = React.useState<ChangelogEntry[]>([]);
  const [visible, setVisible] = React.useState(false);

  // Podpowiedzi (lib/tips.tsx) czekaja, az to okno zniknie.
  React.useEffect(() => {
    setPopupOpen('whatsnew', visible);
    return () => setPopupOpen('whatsnew', false);
  }, [visible]);

  React.useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        // Pierwsze uruchomienie: bez changelogu. TipsProvider ustawia flage i oznacza
        // changelog jako widziany (dawniej robil to koniec slajdow samouczka).
        const onboarded = await getOnboardingSeen();
        if (!onboarded) return;
        const lastSeen = await getLastSeenChangelog();
        const unseen = unseenEntries(lastSeen);
        if (!cancelled && unseen.length > 0) {
          setEntries(unseen);
          setVisible(true);
        }
      } catch {
        // brak SecureStore / błąd, po prostu nie pokazujemy
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const dismiss = React.useCallback(() => {
    setVisible(false);
    if (NEWEST_CHANGELOG_ID) setLastSeenChangelog(NEWEST_CHANGELOG_ID).catch(() => {});
    // SurveyModal czeka na to zamkniecie, zeby nie wyskoczyc na "What's new".
    emitWhatsNewClosed();
  }, []);

  // Nagłówek miesiąca RAZ na grupę, nie przy każdym wpisie. Wcześniej 17 sierpniowych
  // wpisów drukowało „AUGUST 2026" 17 razy (zgłoszenie 2026-08-18). Wpisy są już
  // newest-first, więc kolejne z tym samym `date` po prostu doklejamy do bieżącej grupy.
  const months = React.useMemo(() => {
    const out: { date: string; items: string[] }[] = [];
    for (const e of entries) {
      const last = out[out.length - 1];
      if (last && last.date === e.date) last.items.push(...e.items);
      else out.push({ date: e.date, items: [...e.items] });
    }
    return out;
  }, [entries]);

  if (!visible || entries.length === 0) return null;

  return (
    <Dialog
      visible
      onRequestClose={dismiss}
      title="What's new"
      footer={
        <Pressable style={styles.btn} onPress={dismiss}>
          <Text style={styles.btnText}>Got it</Text>
        </Pressable>
      }
    >
      {months.map((m) => (
        <View key={m.date} style={styles.month}>
          <Text style={styles.entryDate}>{m.date}</Text>
          {m.items.map((it, i) => (
            <View key={i} style={styles.itemRow}>
              <Text style={styles.bullet}>•</Text>
              <Text style={styles.itemText}>{it}</Text>
            </View>
          ))}
        </View>
      ))}
    </Dialog>
  );
}

const styles = StyleSheet.create({
  month: { marginBottom: 16 },
  entryDate: {
    color: theme.accentText,
    fontSize: 12,
    fontWeight: '800',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
    marginBottom: 8,
  },
  itemRow: { flexDirection: 'row', gap: 8, marginBottom: 8 },
  bullet: { color: theme.accentText, fontSize: 15, lineHeight: 21 },
  itemText: { color: theme.fg, fontSize: 15, lineHeight: 21, flex: 1 },
  btn: {
    backgroundColor: theme.accent,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
  },
  btnText: { color: theme.fg, fontSize: 15, fontWeight: '700' },
});
