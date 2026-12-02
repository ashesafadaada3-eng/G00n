import * as Clipboard from 'expo-clipboard';
import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  AppState,
  Linking,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useClient } from '../ClientContext';
import {
  PAYMENT_ENDED,
  SUPPORTER_KEY,
  looksLikeSyncCode,
  paymentText,
  planNote,
  planPrice,
  planTitle,
  statusLine,
  supporterErrorText,
  useSupporter,
} from '../lib/supporter';
import { getDeviceId } from '../storage';
import { fonts, theme } from '../theme';
import type { SupporterPlan } from '../types';

// Co status daje w TEJ paczce (`ready`) i co jest w budowie. Nie obiecujemy jako gotowe
// niczego, czego apka jeszcze nie robi: gotowa funkcja przechodzi tu na `ready: true`
// w tej samej paczce, ktora ja wprowadza.
const EXTRAS: { text: string; ready: boolean }[] = [
  { text: 'Supporter badge in the app', ready: true },
  { text: 'Your vote on what gets built next', ready: false },
  { text: 'New features a few weeks before everyone else', ready: false },
  { text: 'Instant play: the stream is ready before you tap Play', ready: false },
];

const POLL_MS = 15_000;
// Po tym czasie przestajemy odpytywac co chwile; status i tak przyjdzie przy powrocie do apki.
const POLL_FOR_MS = 30 * 60_000;

type PendingPayment = { id: string; status: string; startedAt: number };

export function SupporterScreen() {
  const client = useClient();
  const queryClient = useQueryClient();
  const query = useSupporter();
  const status = query.data;

  const [busyPlan, setBusyPlan] = useState<string | null>(null);
  const [payment, setPayment] = useState<PendingPayment | null>(null);
  const [code, setCode] = useState('');
  const [applying, setApplying] = useState(false);
  const [deviceId, setDeviceId] = useState('');
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    // Wejscie na ekran zawsze pyta serwer: status mogl przyjsc, gdy apka byla zamknieta.
    queryClient.invalidateQueries({ queryKey: SUPPORTER_KEY });
    getDeviceId().then(setDeviceId).catch(() => {});
  }, [queryClient]);

  // Platnosc potwierdza operator powiadomieniem do serwera, wiec apka tylko pyta o wynik:
  // co kilkanascie sekund i od razu po powrocie z przegladarki.
  useEffect(() => {
    if (!payment || PAYMENT_ENDED.has(payment.status)) return;
    let cancelled = false;
    const check = async () => {
      try {
        const res = await client.supporterPayment(payment.id);
        if (cancelled) return;
        if (res.granted) {
          setPayment(null);
          await queryClient.invalidateQueries({ queryKey: SUPPORTER_KEY });
          Alert.alert('Thank you', 'Payment confirmed. Supporter status is active on this device.');
        } else if (res.status !== payment.status) {
          setPayment({ ...payment, status: res.status });
        }
      } catch {
        // brak sieci albo chwilowy blad: nastepna proba za chwile
      }
    };
    const timer = setInterval(() => {
      if (Date.now() - payment.startedAt > POLL_FOR_MS) clearInterval(timer);
      else check();
    }, POLL_MS);
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'active') check();
    });
    return () => {
      cancelled = true;
      clearInterval(timer);
      sub.remove();
    };
  }, [payment, client, queryClient]);

  async function buy(plan: SupporterPlan) {
    setBusyPlan(plan.id);
    try {
      const res = await client.supporterCheckout(plan.id);
      if (!/^https:\/\//.test(res.url)) throw new Error('bad payment url');
      // Najpierw przegladarka: bez niej (np. telewizor) nie ma na co czekac.
      await Linking.openURL(res.url);
      setPayment({ id: res.payment_id, status: 'waiting', startedAt: Date.now() });
    } catch (e) {
      Alert.alert(
        'Payment',
        supporterErrorText(e, 'Could not start the payment. Check your connection and try again.'),
      );
    } finally {
      setBusyPlan(null);
    }
  }

  async function applyCode() {
    const raw = code.trim();
    if (!raw) return;
    const sync = looksLikeSyncCode(raw);
    if (sync && raw.toLowerCase() === deviceId) {
      Alert.alert('That is this device', 'Enter the sync code from your OTHER device.');
      return;
    }
    setApplying(true);
    try {
      const next = sync
        ? await client.linkSupporter(raw.toLowerCase())
        : await client.redeemSupporterCode(raw);
      queryClient.setQueryData(SUPPORTER_KEY, next);
      setCode('');
      Alert.alert(
        'Thank you',
        sync
          ? 'Supporter status from your other device is now active here too.'
          : 'Code accepted. Supporter status is active on this device.',
      );
    } catch (e) {
      Alert.alert(
        'Code not accepted',
        supporterErrorText(e, 'Check the code and your connection, then try again.'),
      );
    } finally {
      setApplying(false);
    }
  }

  async function copyRestoreCode() {
    if (!deviceId) return;
    await Clipboard.setStringAsync(deviceId);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  if (!status) {
    return (
      <View style={[styles.root, styles.center]}>
        {query.isFetching ? (
          <ActivityIndicator color={theme.accentText} />
        ) : (
          <>
            <Text style={styles.body}>Could not load this screen. Check your connection.</Text>
            <Pressable style={styles.secondaryBtn} onPress={() => query.refetch()}>
              <Text style={styles.secondaryText}>Try again</Text>
            </Pressable>
          </>
        )}
      </View>
    );
  }

  const ready = EXTRAS.filter((x) => x.ready);
  const planned = EXTRAS.filter((x) => !x.ready);
  const showPlans = !status.lifetime && status.plans.length > 0;

  return (
    <ScrollView
      style={styles.root}
      contentContainerStyle={styles.scroll}
      keyboardShouldPersistTaps="handled"
    >
      {status.active ? (
        <View style={[styles.card, styles.activeCard]}>
          <Text style={styles.activeTitle}>★  {statusLine(status)}</Text>
          <Text style={styles.body}>
            Thank you. You are keeping Goon free and ad-free for everyone.
          </Text>
          <Text style={styles.meta}>
            Active on {status.devices} of {status.max_devices} devices
          </Text>
        </View>
      ) : (
        <View style={styles.hero}>
          <Text style={styles.heroTitle}>Become a supporter</Text>
          <Text style={styles.body}>
            Goon stays free, open-source and ad-free for everyone. Supporters pay for the server
            and get a few extras as a thank you. Nothing you use today moves behind a paywall.
          </Text>
        </View>
      )}

      <View style={styles.card}>
        <Text style={styles.cardTitle}>What supporters get</Text>
        {ready.map((x) => (
          <Text key={x.text} style={styles.extra}>
            <Text style={styles.extraMark}>✓  </Text>
            {x.text}
          </Text>
        ))}
        {planned.length > 0 ? (
          <>
            <Text style={styles.subTitle}>In the works</Text>
            {planned.map((x) => (
              <Text key={x.text} style={[styles.extra, styles.extraPlanned]}>
                <Text style={styles.extraMark}>·  </Text>
                {x.text}
              </Text>
            ))}
          </>
        ) : null}
      </View>

      {showPlans ? (
        <View style={styles.card}>
          <Text style={styles.cardTitle}>{status.active ? 'Extend or go lifetime' : 'Pick a plan'}</Text>
          {status.plans.map((plan) => (
            <Pressable
              key={plan.id}
              style={({ pressed }) => [
                styles.plan,
                plan.id === 'year_plus' && styles.planSuggested,
                pressed && styles.planPressed,
                (!status.checkout || busyPlan !== null) && styles.dimmed,
              ]}
              disabled={!status.checkout || busyPlan !== null}
              onPress={() => buy(plan)}
            >
              <View style={styles.planText}>
                <Text style={styles.planTitle}>
                  {planTitle(plan)}
                  {plan.id === 'year_plus' ? <Text style={styles.planTag}>   Suggested</Text> : null}
                </Text>
                <Text style={styles.planNote}>{planNote(plan)}</Text>
              </View>
              {busyPlan === plan.id ? (
                <ActivityIndicator color={theme.fg} />
              ) : (
                <Text style={styles.planPrice}>{planPrice(plan)}</Text>
              )}
            </Pressable>
          ))}
          <Text style={styles.meta}>
            {status.checkout
              ? 'One-time payment in crypto on a hosted payment page. No account, no card details, no auto-renewal.'
              : 'Payments are not open yet. If you have a supporter code, enter it below.'}
          </Text>
          {payment ? (
            <View style={styles.paymentBox}>
              {PAYMENT_ENDED.has(payment.status) ? null : (
                <ActivityIndicator color={theme.accentText} style={styles.paymentSpinner} />
              )}
              <Text style={styles.paymentText}>{paymentText(payment.status)}</Text>
            </View>
          ) : null}
        </View>
      ) : null}

      <View style={styles.card}>
        <Text style={styles.cardTitle}>Have a code?</Text>
        <Text style={styles.body}>
          Enter a supporter code, or the sync code of a device that already has support.
        </Text>
        <TextInput
          style={styles.input}
          value={code}
          onChangeText={setCode}
          placeholder="code"
          placeholderTextColor={theme.mutedDim}
          autoCapitalize="none"
          autoCorrect={false}
          editable={!applying}
          onSubmitEditing={applyCode}
          returnKeyType="done"
        />
        <Pressable
          style={[styles.secondaryBtn, (applying || !code.trim()) && styles.dimmed]}
          disabled={applying || !code.trim()}
          onPress={applyCode}
        >
          <Text style={styles.secondaryText}>{applying ? 'Checking…' : 'Apply'}</Text>
        </Pressable>
      </View>

      {status.active ? (
        <View style={styles.card}>
          <Text style={styles.cardTitle}>Your other devices</Text>
          <Text style={styles.body}>
            Support covers up to {status.max_devices} of your devices. Save the code below: enter
            it under "Have a code?" on another device, or here after a reinstall, to bring your
            support along.
          </Text>
          <Pressable style={styles.restoreRow} onPress={copyRestoreCode}>
            <Text style={styles.restoreCode} numberOfLines={1}>
              {deviceId || '…'}
            </Text>
            <Text style={[styles.restoreCopy, copied && { color: theme.good }]}>
              {copied ? 'Copied' : 'Copy'}
            </Text>
          </Pressable>
        </View>
      ) : null}
    </ScrollView>
  );
}

// Akapity bez fontFamily: z GeneralSans Android mierzy wieloliniowy tekst na mniej linii,
// niz rysuje, i ostatnia znika. Naglowki i jednoliniowe etykiety maja kroj jawnie.
const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  center: { alignItems: 'center', justifyContent: 'center', padding: 24 },
  scroll: { padding: 16, paddingBottom: 48 },

  hero: { marginBottom: 16, paddingHorizontal: 4 },
  heroTitle: { color: theme.fg, fontSize: 28, fontFamily: fonts.display, marginBottom: 8 },
  body: { color: theme.muted, fontSize: 14, lineHeight: 20 },
  meta: { color: theme.muted, fontSize: 12, lineHeight: 17, marginTop: 10 },

  card: {
    backgroundColor: theme.card,
    borderWidth: 1,
    borderColor: theme.border,
    borderRadius: 14,
    padding: 16,
    marginBottom: 14,
  },
  activeCard: { borderColor: theme.accentSecondary },
  activeTitle: { color: theme.accentSecondary, fontSize: 17, fontFamily: fonts.display, marginBottom: 8 },
  cardTitle: { color: theme.fg, fontSize: 17, fontFamily: fonts.display, marginBottom: 10 },
  subTitle: { color: theme.muted, fontSize: 13, fontFamily: fonts.medium, marginTop: 12, marginBottom: 2 },
  extra: { color: theme.fg, fontSize: 14, lineHeight: 20, marginTop: 6 },
  extraPlanned: { color: theme.muted },
  extraMark: { color: theme.accentSecondary },

  plan: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.borderStrong,
    borderRadius: 12,
    paddingVertical: 14,
    paddingHorizontal: 14,
    marginBottom: 10,
  },
  planSuggested: { borderColor: theme.accentSecondary },
  planPressed: { backgroundColor: theme.card },
  planText: { flex: 1, paddingRight: 12 },
  planTitle: { color: theme.fg, fontSize: 16, fontFamily: fonts.display },
  planTag: { color: theme.accentSecondary, fontSize: 12, fontFamily: fonts.medium },
  planNote: { color: theme.muted, fontSize: 12, lineHeight: 17, marginTop: 3 },
  planPrice: { color: theme.fg, fontSize: 20, fontFamily: fonts.display },

  paymentBox: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: 12,
    padding: 12,
    borderRadius: 10,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
  },
  paymentSpinner: { marginRight: 10 },
  paymentText: { flex: 1, color: theme.fg, fontSize: 13, lineHeight: 18 },

  input: {
    backgroundColor: theme.bgElevated,
    borderColor: theme.borderStrong,
    borderWidth: 1,
    borderRadius: 8,
    color: theme.fg,
    fontSize: 14,
    paddingHorizontal: 12,
    paddingVertical: 10,
    marginTop: 12,
  },
  secondaryBtn: {
    marginTop: 12,
    paddingVertical: 12,
    paddingHorizontal: 16,
    borderRadius: 10,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
    alignItems: 'center',
  },
  secondaryText: { color: theme.accentText, fontSize: 14, fontFamily: fonts.display },
  dimmed: { opacity: 0.5 },

  restoreRow: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: 12,
    padding: 12,
    borderRadius: 10,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
  },
  restoreCode: { flex: 1, color: theme.fg, fontSize: 12, fontFamily: fonts.mono, marginRight: 12 },
  restoreCopy: { color: theme.accentText, fontSize: 14, fontFamily: fonts.display },
});
