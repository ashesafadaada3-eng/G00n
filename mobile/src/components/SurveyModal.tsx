/**
 * Jednorazowa ankieta (6 pytan + jedno pole wolne), pomijalna, raz na urzadzenie.
 *
 * Kiedy: nie przy pierwszym uruchomieniu, tylko dla urzadzen, ktore apki realnie uzywaja (backend liczy
 * obejrzane sceny, GET /survey/current), nigdy razem z popupem "What's new" (czeka na jego
 * zamkniecie przez popupBus). "Not now" i wyslanie zapisuja flage lokalnie, wiec ankieta
 * nie wraca. Blad sieci przy wysylce nie zapisuje flagi, apka sprobuje przy nastepnym
 * uruchomieniu. Klucze pytan i opcji musza zgadzac sie z app/api/survey.py.
 */
import React from 'react';
import {
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { useClient } from '../ClientContext';
import { unseenEntries } from '../changelog';
import { APP_VERSION } from '../lib/appVersion';
import { onWhatsNewClosed, setPopupOpen } from '../lib/popupBus';
import {
  getLastSeenChangelog,
  getOnboardingSeen,
  getSurveyDone,
  setSurveyDone,
} from '../storage';
import { theme } from '../theme';
import { Dialog } from '../ui';

export const SURVEY_ID = '2026-10';

type Option = { value: string; label: string; text?: boolean };
type Question = {
  key: string;
  title: string;
  hint?: string;
  multi?: boolean;
  /** Maksymalna liczba zaznaczen przy multi (wymusza priorytety). */
  max?: number;
  options: Option[];
};

const QUESTIONS: Question[] = [
  {
    key: 'source',
    title: 'How did you find Goon?',
    options: [
      { value: 'mobilism', label: 'Mobilism forum' },
      { value: 'f95zone', label: 'F95zone' },
      { value: 'stash', label: 'Stash community (forum, GitHub, Reddit)' },
      { value: 'google', label: 'Google search (a performer or studio page)' },
      { value: 'telegram', label: 'Telegram' },
      { value: 'reddit', label: 'Reddit (other)' },
      { value: 'friend', label: 'A friend' },
      { value: 'list', label: 'A list of sites or apps (FMHY and similar)' },
      { value: 'other', label: 'Somewhere else', text: true },
    ],
  },
  {
    key: 'use',
    title: 'What do you use most?',
    hint: 'Pick up to three.',
    multi: true,
    max: 3,
    options: [
      { value: 'scenes', label: 'Browsing scenes' },
      { value: 'performers_studios', label: 'Performers and studios' },
      { value: 'movies', label: 'Movies' },
      { value: 'edge', label: 'Edge (clips)' },
      { value: 'jav', label: 'JAV' },
      { value: 'favorites', label: 'Favorites and new-scene badges' },
      { value: 'saved_searches', label: 'Saved searches' },
      { value: 'cast_tv', label: 'Chromecast or Android TV' },
    ],
  },
  {
    key: 'pain',
    title: 'What annoys you most?',
    options: [
      { value: 'playback_fails', label: 'Videos that fail to play on some sites' },
      { value: 'slow', label: 'Slow loading' },
      { value: 'missing_sites', label: 'Sites that are missing' },
      { value: 'missing_performers', label: 'Performers or scenes that are missing' },
      { value: 'missing_orientation', label: 'Too little gay or trans content, or too much of it' },
      { value: 'updates', label: 'Updating the app' },
      { value: 'nothing', label: 'Nothing, it is fine' },
      { value: 'other', label: 'Something else', text: true },
    ],
  },
  {
    key: 'pay_for',
    title: 'What would you pay a few dollars a year for?',
    hint: 'Pick any.',
    multi: true,
    options: [
      { value: 'notifications', label: 'Alerts when favorite performers have new scenes' },
      { value: 'instant_play', label: 'Instant play and video previews' },
      { value: 'cast_tv', label: 'Chromecast and Android TV' },
      { value: 'early_access', label: 'Early access and a vote on what gets built' },
      { value: 'community', label: 'A private community' },
      { value: 'nothing', label: 'Nothing' },
      { value: 'donate', label: 'I would rather donate' },
    ],
  },
  {
    key: 'pay_how',
    title: 'If you paid, how?',
    options: [
      { value: 'have_crypto', label: 'Crypto, I already have some' },
      { value: 'crypto_if_easy', label: 'Crypto, if I can buy it right in the app' },
      { value: 'card_only', label: 'Card only' },
      { value: 'wont_pay', label: 'I would not pay' },
    ],
  },
  {
    key: 'price',
    title: 'A fair price per year?',
    options: [
      { value: '0', label: 'Free only' },
      { value: '5', label: '$5' },
      { value: '10', label: '$10' },
      { value: '20', label: '$20' },
      { value: '30', label: '$30 or more' },
    ],
  },
];

// Ostatni krok to pole wolne, stad +1.
const TOTAL_STEPS = QUESTIONS.length + 1;

export function SurveyModal() {
  const client = useClient();
  const [visible, setVisible] = React.useState(false);
  // Podpowiedzi (lib/tips.tsx) czekaja, az ankieta zniknie.
  React.useEffect(() => {
    setPopupOpen('survey', visible);
    return () => setPopupOpen('survey', false);
  }, [visible]);
  const [step, setStep] = React.useState(0);
  const [answers, setAnswers] = React.useState<Record<string, string[]>>({});
  const [otherText, setOtherText] = React.useState<Record<string, string>>({});
  const [freeText, setFreeText] = React.useState('');
  const [sending, setSending] = React.useState(false);
  const [sent, setSent] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    let cancelled = false;
    let unsub: (() => void) | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    (async () => {
      try {
        if (!(await getOnboardingSeen())) return;
        if (await getSurveyDone(SURVEY_ID)) return;
        const cur = await client.getCurrentSurvey();
        if (cancelled || cur.id !== SURVEY_ID || !cur.eligible) return;
        if (cur.answered) {
          setSurveyDone(SURVEY_ID).catch(() => {});
          return;
        }
        const show = () => {
          if (!cancelled) setVisible(true);
        };
        const lastSeen = await getLastSeenChangelog();
        if (unseenEntries(lastSeen).length > 0) {
          // "What's new" wyskoczy przy tym uruchomieniu, ankieta dopiero po nim.
          unsub = onWhatsNewClosed(() => {
            timer = setTimeout(show, 700);
          });
        } else {
          timer = setTimeout(show, 1500);
        }
      } catch {
        // brak sieci / SecureStore: po prostu nie pytamy
      }
    })();
    return () => {
      cancelled = true;
      if (unsub) unsub();
      if (timer) clearTimeout(timer);
    };
  }, [client]);

  const question = step < QUESTIONS.length ? QUESTIONS[step] : null;
  const selected = question ? answers[question.key] ?? [] : [];

  const toggle = React.useCallback(
    (q: Question, value: string) => {
      setAnswers((prev) => {
        const cur = prev[q.key] ?? [];
        if (!q.multi) return { ...prev, [q.key]: [value] };
        if (cur.includes(value)) return { ...prev, [q.key]: cur.filter((v) => v !== value) };
        if (q.max && cur.length >= q.max) return prev;
        return { ...prev, [q.key]: [...cur, value] };
      });
    },
    [],
  );

  const canAdvance = question ? selected.length > 0 : true;

  const dismiss = React.useCallback(() => {
    setVisible(false);
    setSurveyDone(SURVEY_ID).catch(() => {});
  }, []);

  const submit = React.useCallback(async () => {
    if (sending) return;
    setSending(true);
    setError(null);
    const payload: Record<string, string | string[]> = {};
    for (const q of QUESTIONS) {
      const vals = answers[q.key] ?? [];
      if (vals.length === 0) continue;
      payload[q.key] = q.multi ? vals : vals[0];
      const txt = (otherText[q.key] ?? '').trim();
      if (!q.multi && vals[0] === 'other' && txt) payload[`${q.key}_text`] = txt;
    }
    try {
      await client.submitSurvey(SURVEY_ID, {
        answers: payload,
        free_text: freeText.trim() || null,
        app_version: APP_VERSION,
      });
      await setSurveyDone(SURVEY_ID).catch(() => {});
      setSent(true);
      setTimeout(() => setVisible(false), 1400);
    } catch {
      setError('Could not send. Check your connection and try again.');
    } finally {
      setSending(false);
    }
  }, [answers, client, freeText, otherText, sending]);

  if (!visible) return null;

  const showOtherInput =
    question && !question.multi && selected[0] === 'other' && question.options.some((o) => o.text);

  return (
    <Dialog
      visible
      onRequestClose={dismiss}
      title={sent ? 'Thank you' : step === 0 ? 'One-minute survey' : 'Survey'}
      headerRight={
        sent ? null : (
          <Text style={styles.progress}>
            {step + 1}/{TOTAL_STEPS}
          </Text>
        )
      }
      footer={
        sent ? null : (
          <View style={styles.buttons}>
            {step === 0 ? (
              <Pressable style={styles.btnGhost} onPress={dismiss}>
                <Text style={styles.btnGhostText}>Not now</Text>
              </Pressable>
            ) : (
              <Pressable style={styles.btnGhost} onPress={() => setStep((s) => s - 1)}>
                <Text style={styles.btnGhostText}>Back</Text>
              </Pressable>
            )}
            {question ? (
              <Pressable
                style={[styles.btn, !canAdvance && styles.btnDisabled]}
                disabled={!canAdvance}
                onPress={() => setStep((s) => s + 1)}
              >
                <Text style={styles.btnText}>Next</Text>
              </Pressable>
            ) : (
              <Pressable
                style={[styles.btn, sending && styles.btnDisabled]}
                disabled={sending}
                onPress={submit}
              >
                <Text style={styles.btnText}>{sending ? 'Sending' : 'Send'}</Text>
              </Pressable>
            )}
          </View>
        )
      }
    >
      {sent ? (
        <Text style={styles.hint}>Your answers decide what gets built next.</Text>
      ) : (
        <>
          {step === 0 ? (
            <Text style={styles.intro}>
              Six quick questions. They decide what we build next and how Goon stays
              online. No account, no tracking, just your answers.
            </Text>
          ) : null}
          {question ? (
            <>
              <Text style={styles.question}>{question.title}</Text>
              {question.hint ? <Text style={styles.hint}>{question.hint}</Text> : null}
              {question.options.map((o) => {
                const on = selected.includes(o.value);
                return (
                  <Pressable
                    key={o.value}
                    onPress={() => toggle(question, o.value)}
                    style={({ pressed }) => [
                      styles.option,
                      on && styles.optionOn,
                      pressed && styles.optionPressed,
                    ]}
                    accessibilityRole={question.multi ? 'checkbox' : 'radio'}
                    accessibilityState={{ checked: on }}
                  >
                    <View
                      style={[
                        styles.mark,
                        question.multi ? styles.markSquare : styles.markRound,
                        on && styles.markOn,
                      ]}
                    >
                      {on ? <Text style={styles.markTick}>✓</Text> : null}
                    </View>
                    <Text style={[styles.optionText, on && styles.optionTextOn]}>
                      {o.label}
                    </Text>
                  </Pressable>
                );
              })}
              {showOtherInput ? (
                <TextInput
                  value={otherText[question.key] ?? ''}
                  onChangeText={(t) =>
                    setOtherText((prev) => ({ ...prev, [question.key]: t }))
                  }
                  placeholder="Tell us where or what (optional)"
                  placeholderTextColor={theme.mutedDim}
                  style={styles.input}
                  maxLength={200}
                />
              ) : null}
            </>
          ) : (
            <>
              <Text style={styles.question}>One thing you would add or change?</Text>
              <Text style={styles.hint}>Optional.</Text>
              <TextInput
                value={freeText}
                onChangeText={setFreeText}
                placeholder="A feature, a site, anything"
                placeholderTextColor={theme.mutedDim}
                style={[styles.input, styles.inputTall]}
                multiline
                maxLength={2000}
                textAlignVertical="top"
              />
              {error ? <Text style={styles.error}>{error}</Text> : null}
            </>
          )}
        </>
      )}
    </Dialog>
  );
}

const styles = StyleSheet.create({
  progress: { color: theme.mutedDim, fontSize: 13, fontWeight: '700' },
  intro: { color: theme.muted, fontSize: 14, lineHeight: 20, marginBottom: 12 },
  question: { color: theme.fg, fontSize: 17, fontWeight: '700', marginBottom: 4 },
  hint: { color: theme.muted, fontSize: 13, lineHeight: 18, marginBottom: 10 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingVertical: 11,
    paddingHorizontal: 12,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: theme.border,
    backgroundColor: theme.card,
    marginBottom: 8,
  },
  optionOn: { borderColor: theme.accent, backgroundColor: theme.bg },
  optionPressed: { opacity: 0.8 },
  mark: {
    width: 22,
    height: 22,
    borderWidth: 2,
    borderColor: theme.borderStrong,
    alignItems: 'center',
    justifyContent: 'center',
  },
  markRound: { borderRadius: 11 },
  markSquare: { borderRadius: 5 },
  markOn: { borderColor: theme.accent, backgroundColor: theme.accent },
  markTick: { color: theme.fg, fontSize: 13, fontWeight: '900', lineHeight: 16 },
  optionText: { color: theme.fg, fontSize: 15, lineHeight: 20, flex: 1 },
  optionTextOn: { fontWeight: '700' },
  input: {
    marginTop: 4,
    marginBottom: 8,
    color: theme.fg,
    fontSize: 15,
    backgroundColor: theme.bg,
    borderWidth: 1,
    borderColor: theme.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  inputTall: { minHeight: 110 },
  error: { color: theme.bad, fontSize: 13, marginTop: 6 },
  buttons: { flexDirection: 'row', gap: 10 },
  btn: {
    flex: 1,
    backgroundColor: theme.accent,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
  },
  btnDisabled: { opacity: 0.45 },
  btnText: { color: theme.fg, fontSize: 15, fontWeight: '700' },
  btnGhost: {
    flex: 1,
    borderRadius: 10,
    paddingVertical: 12,
    alignItems: 'center',
    borderWidth: 1,
    borderColor: theme.border,
  },
  btnGhostText: { color: theme.muted, fontSize: 15, fontWeight: '700' },
});
