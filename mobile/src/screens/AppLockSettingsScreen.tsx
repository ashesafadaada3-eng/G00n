import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Linking,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';
import * as Clipboard from 'expo-clipboard';
import { useQueryClient } from '@tanstack/react-query';
import { ApiError } from '../api';
import { useClient } from '../ClientContext';
import { DOUBLE_TAP_OPTIONS, getDeviceId } from '../storage';
import {
  AppLockSettings,
  authenticateOwner,
  biometricAvailable,
  clearPin,
  getSettings,
  ownerAuthAvailable,
  setBioEnabled,
  setEnabled,
  setPin,
  setTimeoutSeconds,
  verifyPin,
} from '../lib/applock';
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { APP_VERSION } from '../lib/appVersion';
import { SUPPORTER_KEY, statusLine, supporterErrorText, supporterVisible, useSupporter } from '../lib/supporter';
import { OPTIONAL_TABS } from '../lib/tabs';
import { useResetTips } from '../lib/tips';
import { usePreferences } from '../PreferencesContext';
import type { DefaultQuality, VideoBuffer } from '../storage';
import type { RootStackParamList } from '../navigation';
import { theme } from '../theme';
import { PinEntry } from './PinEntry';
import { TileLayoutSheet } from '../components/TileLayoutSheet';

const TIMEOUT_OPTIONS: { label: string; seconds: number }[] = [
  { label: 'Immediately', seconds: 0 },
  { label: '30 sec', seconds: 30 },
  { label: '1 min', seconds: 60 },
  { label: '5 min', seconds: 300 },
  { label: '15 min', seconds: 900 },
];

const QUALITY_OPTIONS: { label: string; value: DefaultQuality }[] = [
  { label: 'Ask', value: 'auto' },
  { label: '4K', value: 2160 },
  { label: '1080p', value: 1080 },
  { label: '720p', value: 720 },
  { label: '480p', value: 480 },
  { label: 'Lowest', value: 'lowest' },
];

const BUFFER_OPTIONS: { label: string; value: VideoBuffer }[] = [
  { label: 'Standard', value: 'standard' },
  { label: 'More', value: 'more' },
  { label: 'Max', value: 'max' },
];

type Stage = 'menu' | 'enter-current' | 'set-new' | 'confirm-new' | 'disable-confirm';

export function AppLockSettingsScreen({ onLogout }: { onLogout?: () => void }) {
  const [settings, setSettings] = useState<AppLockSettings | null>(null);
  const [bioAvailable, setBioAvailable] = useState(false);
  const [ownerAuth, setOwnerAuth] = useState(false);
  const [stage, setStage] = useState<Stage>('menu');
  const [newPin, setNewPin] = useState('');
  const [errorText, setErrorText] = useState<string | null>(null);
  const [tileSheetOpen, setTileSheetOpen] = useState(false);
  const resetTips = useResetTips();
  const {
    gridColumns,
    tileStyle,
    defaultQuality,
    setDefaultQuality,
    autoRotate,
    setAutoRotate,
    doubleTapSeekSec,
    setDoubleTapSeekSec,
    autoplayNext,
    setAutoplayNext,
    videoBuffer,
    setVideoBuffer,
    tapToPlay,
    setTapToPlay,
    hiddenTabs,
    setTabHidden,
  } = usePreferences();
  const navigation = useNavigation<NativeStackNavigationProp<RootStackParamList>>();
  const client = useClient();
  // Sam host, bez schematu: user ma zobaczyc, czy siedzi na instancji publicznej,
  // czy na wlasnym serwerze.
  const backendHost = client ? client.baseUrl.replace(/^https?:\/\//, '') : null;
  const queryClient = useQueryClient();
  const supporter = useSupporter();
  const [deviceId, setDeviceId] = useState('');
  const [importCode, setImportCode] = useState('');
  const [importing, setImporting] = useState(false);

  async function refresh() {
    const [s, bio, dev, owner] = await Promise.all([
      getSettings(),
      biometricAvailable(),
      getDeviceId(),
      ownerAuthAvailable(),
    ]);
    setSettings(s);
    setBioAvailable(bio);
    setOwnerAuth(owner);
    setDeviceId(dev);
  }

  useEffect(() => {
    refresh();
  }, []);

  const copyCode = async () => {
    await Clipboard.setStringAsync(deviceId);
    Alert.alert('Copied', 'Your sync code is on the clipboard. Paste it on your other device.');
  };

  const runImport = async () => {
    const code = importCode.trim();
    if (!code) return;
    if (code === deviceId) {
      Alert.alert('That is this device', 'Enter the sync code from your OTHER device.');
      return;
    }
    setImporting(true);
    try {
      const res = await client.importFromDevice(code);
      const total = Object.values(res.imported || {}).reduce((a, b) => a + b, 0);
      // Odśwież wszystkie widoki stanu, żeby zaimportowane od razu było widać.
      ['favorites', 'favorites-scenes', 'favorites-movies', 'favorites-studios'].forEach((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      );
      setImportCode('');
      // Status wspierajacego jedzie z kodem synchronizacji: jesli tamto urzadzenie go ma,
      // to przypinamy rowniez to. 404 (tamto bez statusu albo serwer bez tej funkcji) jest
      // zwyklym przypadkiem i nic o nim nie mowimy; 409 tutaj to juz tylko limit urzadzen.
      let supporterNote = '';
      if (!supporter.data?.active) {
        try {
          const st = await client.linkSupporter(code);
          queryClient.setQueryData(SUPPORTER_KEY, st);
          if (st.active) supporterNote = 'Supporter status from that device is now active here too.';
        } catch (e) {
          if (e instanceof ApiError && e.status === 409) supporterNote = supporterErrorText(e, '');
        }
      }
      const gap = supporterNote ? '\n\n' : '';
      Alert.alert(
        total > 0 ? 'Imported' : 'Nothing new',
        (total > 0
          ? `Added ${total} item(s) from the other device (favorites, saved searches, hidden list, watch progress).`
          : 'That device had nothing you do not already have.') +
          gap +
          supporterNote,
      );
    } catch {
      Alert.alert('Import failed', 'Check the code and your connection, then try again.');
    } finally {
      setImporting(false);
    }
  };

  // Zapomniany PIN: odcisk albo blokada ekranu telefonu zamiast starego PIN-u. Bez blokady
  // na telefonie nie ma czym potwierdzic wlasciciela, wiec tylko wyjasniamy, co zrobic.
  const forgotPin = (onConfirmed: () => Promise<void> | void) => ({
    label: 'Forgot PIN?',
    onPress: async () => {
      if (!ownerAuth) {
        Alert.alert(
          'Forgot PIN',
          'This phone has no fingerprint or screen lock, so Goon cannot check it is you. ' +
            'Reinstalling the app removes the PIN. Copy your sync code first (Backup & sync below) ' +
            'to keep your favourites.',
        );
        return;
      }
      if (await authenticateOwner()) {
        setErrorText(null);
        await onConfirmed();
      }
    },
  });

  if (!settings) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.muted} />
      </View>
    );
  }

  // key={stage} przy kazdym PinEntry: bez niego React zostawial ten sam komponent miedzy
  // etapami i wpisane cyfry przechodzily dalej. Potwierdzenie startowalo z wpisanym juz
  // PIN-em, a przy zmianie PIN-u nowe cyfry doklejaly sie do starych i zapisywal sie
  // sklejony PIN (np. 11112222), ktorego user nie znal (zgloszenie a8d85930).
  if (stage === 'enter-current') {
    return (
      <PinEntry
        key={stage}
        title="Enter current PIN"
        error={errorText}
        onCancel={() => {
          setStage('menu');
          setErrorText(null);
        }}
        onSubmit={async (candidate) => {
          const ok = await verifyPin(candidate);
          if (!ok) {
            setErrorText('Incorrect PIN');
            return;
          }
          setErrorText(null);
          setStage('set-new');
        }}
        footerAction={forgotPin(() => setStage('set-new'))}
      />
    );
  }

  if (stage === 'set-new') {
    return (
      <PinEntry
        key={stage}
        title="Enter new PIN (4-8 digits)"
        error={errorText}
        onCancel={() => {
          setStage('menu');
          setErrorText(null);
          setNewPin('');
        }}
        onSubmit={async (candidate) => {
          if (candidate.length < 4) {
            setErrorText('Min. 4 digits');
            return;
          }
          setNewPin(candidate);
          setErrorText(null);
          setStage('confirm-new');
        }}
      />
    );
  }

  if (stage === 'confirm-new') {
    return (
      <PinEntry
        key={stage}
        title="Confirm PIN"
        error={errorText}
        onCancel={() => {
          setStage('menu');
          setErrorText(null);
          setNewPin('');
        }}
        onSubmit={async (candidate) => {
          if (candidate !== newPin) {
            setErrorText('PINs do not match');
            return;
          }
          await setPin(newPin);
          await setEnabled(true);
          setNewPin('');
          setErrorText(null);
          setStage('menu');
          await refresh();
          Alert.alert('Done', 'PIN saved. App lock enabled.');
        }}
      />
    );
  }

  if (stage === 'disable-confirm') {
    return (
      <PinEntry
        key={stage}
        title="Enter PIN to disable lock"
        error={errorText}
        onCancel={() => {
          setStage('menu');
          setErrorText(null);
        }}
        onSubmit={async (candidate) => {
          const ok = await verifyPin(candidate);
          if (!ok) {
            setErrorText('Incorrect PIN');
            return;
          }
          await setEnabled(false);
          await setBioEnabled(false);
          await clearPin();
          setErrorText(null);
          setStage('menu');
          await refresh();
        }}
        footerAction={forgotPin(async () => {
          await setEnabled(false);
          await setBioEnabled(false);
          await clearPin();
          setStage('menu');
          await refresh();
        })}
      />
    );
  }

  return (
    <ScrollView style={styles.root} contentContainerStyle={{ paddingBottom: 40 }}>
      {/* Darowizna i backend byly w gornej belce; belka znikla 2026-09-07. */}
      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Support the project</Text>
        <Text style={styles.hint}>
          Goon is free, open-source and ad-free. Donations cover the server and the API keys.
        </Text>
        {supporterVisible(supporter.data) ? (
          <>
            {supporter.data?.active ? (
              <Text style={styles.supporterLine}>★  {statusLine(supporter.data)}</Text>
            ) : null}
            <Pressable style={styles.actionBtn} onPress={() => navigation.navigate('Supporter')}>
              <Text style={styles.actionText}>
                {supporter.data?.active ? '★  Supporter' : '★  Become a supporter'}
              </Text>
            </Pressable>
          </>
        ) : null}
        <Pressable style={styles.actionBtn} onPress={() => navigation.navigate('Donate')}>
          <Text style={styles.actionText}>♥  Donate</Text>
        </Pressable>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Backend</Text>
        <Text style={styles.hint}>
          {backendHost ? `Connected to ${backendHost}` : 'Not connected'}
        </Text>
        {onLogout ? (
          <Pressable
            style={styles.actionBtn}
            onPress={() =>
              Alert.alert('Switch backend', 'Sign out and pick the public instance or your own server?', [
                { text: 'Cancel', style: 'cancel' },
                { text: 'Sign out', style: 'destructive', onPress: onLogout },
              ])
            }
          >
            <Text style={styles.actionText}>Switch backend / sign out</Text>
          </Pressable>
        ) : null}
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>App lock</Text>

        <View style={styles.row}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Enabled</Text>
            <Text style={styles.hint}>
              {settings.enabled ? 'Requires PIN at startup and after a break' : 'Disabled'}
            </Text>
          </View>
          <Switch
            value={settings.enabled}
            onValueChange={(v) => {
              if (v) {
                setStage('set-new');
              } else if (settings.hasPin) {
                setStage('disable-confirm');
              } else {
                setEnabled(false).then(refresh);
              }
            }}
            trackColor={{ true: theme.accent, false: theme.border }}
            thumbColor={theme.fg}
          />
        </View>

        {settings.enabled && settings.hasPin ? (
          <Pressable
            style={styles.actionBtn}
            onPress={() => {
              setStage('enter-current');
              setErrorText(null);
            }}
          >
            <Text style={styles.actionText}>Change PIN</Text>
          </Pressable>
        ) : null}
      </View>

      {settings.enabled ? (
        <>
          <View style={styles.section}>
            <Text style={styles.sectionTitle}>Biometrics</Text>
            <View style={styles.row}>
              <View style={{ flex: 1 }}>
                <Text style={styles.label}>Fingerprint / Face Unlock</Text>
                <Text style={styles.hint}>
                  {bioAvailable
                    ? 'Faster unlocking, PIN as fallback'
                    : 'No biometrics on this device'}
                </Text>
              </View>
              <Switch
                value={settings.bioEnabled && bioAvailable}
                disabled={!bioAvailable}
                onValueChange={async (v) => {
                  await setBioEnabled(v);
                  await refresh();
                }}
                trackColor={{ true: theme.accent, false: theme.border }}
                thumbColor={theme.fg}
              />
            </View>
          </View>

          <View style={styles.section}>
            <Text style={styles.sectionTitle}>Time until lock</Text>
            <Text style={styles.hint}>How long to wait after leaving the app before locking</Text>
            <View style={styles.chipRow}>
              {TIMEOUT_OPTIONS.map((opt) => {
                const active = settings.timeoutSeconds === opt.seconds;
                return (
                  <Pressable
                    key={opt.seconds}
                    style={[styles.chip, active && styles.chipActive]}
                    onPress={async () => {
                      await setTimeoutSeconds(opt.seconds);
                      await refresh();
                    }}
                  >
                    <Text style={[styles.chipText, active && styles.chipTextActive]}>
                      {opt.label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>
          </View>
        </>
      ) : null}

      <View style={styles.section}>
        <Text style={styles.hint}>
          The app is also hidden in the recent apps list and blocks screenshots.
        </Text>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Content</Text>
        <Pressable style={styles.row} onPress={() => navigation.navigate('Blacklist')}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Hidden content</Text>
            <Text style={styles.hint}>Hide tags, performers or studios you never want to see</Text>
          </View>
          <Text style={styles.linkValue}>›</Text>
        </Pressable>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Grid</Text>
        <Pressable style={styles.row} onPress={() => setTileSheetOpen(true)}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Tile layout</Text>
            <Text style={styles.hint}>
              {gridColumns === 1 ? '1 column' : `${gridColumns} columns`}
              {tileStyle.title === 'over' ? ', title on image' : tileStyle.title === 'off' ? ', no title' : ''}
              . Corners, title and badges, with a preview.
            </Text>
          </View>
          <Text style={styles.linkValue}>›</Text>
        </Pressable>
      </View>
      <TileLayoutSheet visible={tileSheetOpen} onClose={() => setTileSheetOpen(false)} />

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Playback</Text>
        <Text style={styles.hint}>
          Default quality, auto-picked when available so you skip the chooser. "Ask" shows
          the quality menu every time (movie parts always ask).
        </Text>
        <View style={styles.chipRow}>
          {QUALITY_OPTIONS.map((opt) => {
            const active = defaultQuality === opt.value;
            return (
              <Pressable
                key={String(opt.value)}
                style={[styles.chip, active && styles.chipActive]}
                onPress={() => setDefaultQuality(opt.value)}
              >
                <Text style={[styles.chipText, active && styles.chipTextActive]}>
                  {opt.label}
                </Text>
              </Pressable>
            );
          })}
        </View>
        <Text style={[styles.label, { marginTop: 16 }]}>Double-tap skip</Text>
        <Text style={styles.hint}>How far a double tap on the left or right side of the video jumps.</Text>
        <View style={styles.chipRow}>
          {DOUBLE_TAP_OPTIONS.map((sec) => {
            const active = doubleTapSeekSec === sec;
            return (
              <Pressable
                key={sec}
                style={[styles.chip, active && styles.chipActive]}
                onPress={() => setDoubleTapSeekSec(sec)}
              >
                <Text style={[styles.chipText, active && styles.chipTextActive]}>{sec} s</Text>
              </Pressable>
            );
          })}
        </View>
        <View style={[styles.row, { marginTop: 16 }]}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Autoplay next video</Text>
            <Text style={styles.hint}>
              {autoplayNext
                ? 'When a scene ends, a similar one starts after a short countdown'
                : 'When a scene ends, a similar one is suggested but does not start'}
            </Text>
          </View>
          <Switch value={autoplayNext} onValueChange={setAutoplayNext} />
        </View>
        <View style={[styles.row, { marginTop: 16 }]}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Tap a scene to play it</Text>
            <Text style={styles.hint}>
              {tapToPlay
                ? 'Tapping a scene starts it right away, and Back returns to the list. The ⓘ button on the tile opens its details.'
                : 'Tapping a scene opens its details. The ▶ button on the tile plays it right away.'}
            </Text>
          </View>
          <Switch value={tapToPlay} onValueChange={setTapToPlay} />
        </View>
        <Text style={[styles.label, { marginTop: 16 }]}>Video buffer</Text>
        <Text style={styles.hint}>
          How much of the video loads ahead. More and Max make skipping within the loaded part
          instant, but use more memory and data. On a weak connection Standard stutters less.
          Applies to the next video.
        </Text>
        <View style={styles.chipRow}>
          {BUFFER_OPTIONS.map((opt) => {
            const active = videoBuffer === opt.value;
            return (
              <Pressable
                key={opt.value}
                style={[styles.chip, active && styles.chipActive]}
                onPress={() => setVideoBuffer(opt.value)}
              >
                <Text style={[styles.chipText, active && styles.chipTextActive]}>{opt.label}</Text>
              </Pressable>
            );
          })}
        </View>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Bottom tabs</Text>
        <Text style={styles.hint}>Choose which sections show in the bottom bar. Scenes always stays.</Text>
        {OPTIONAL_TABS.map((t, i) => (
          <View key={t} style={[styles.row, i > 0 && { marginTop: 12 }]}>
            <Text style={[styles.label, { flex: 1 }]}>{t}</Text>
            <Switch value={!hiddenTabs.includes(t)} onValueChange={(on) => setTabHidden(t, !on)} />
          </View>
        ))}
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Auto-rotate</Text>
        <Text style={styles.hint}>
          Let the video follow your phone's rotation. Turn this off if the picture keeps
          flipping when the phone lies flat on a table. The fullscreen button still switches
          to landscape.
        </Text>
        <View style={styles.row}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Rotate with the phone</Text>
            <Text style={styles.hint}>
              {autoRotate ? 'Video follows the phone' : 'Video stays upright'}
            </Text>
          </View>
          <Switch value={autoRotate} onValueChange={setAutoRotate} />
        </View>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Backup & sync</Text>
        <Text style={styles.hint}>
          No accounts here, so your favorites, saved searches, hidden list and watch progress
          live on this device. To move them to another phone: copy this device's sync code, then
          paste it into "Restore" on the other phone. Copying, not moving, so this phone keeps
          everything.
        </Text>
        <Pressable style={styles.row} onPress={copyCode}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Your sync code</Text>
            <Text style={styles.hint} numberOfLines={1}>
              {deviceId || '…'}
            </Text>
          </View>
          <Text style={styles.linkValue}>Copy</Text>
        </Pressable>
        <View style={{ marginTop: 12 }}>
          <Text style={styles.label}>Restore from another device</Text>
          <TextInput
            style={styles.codeInput}
            value={importCode}
            onChangeText={setImportCode}
            placeholder="paste the other device's sync code"
            placeholderTextColor={theme.mutedDim}
            autoCapitalize="none"
            autoCorrect={false}
            editable={!importing}
          />
          <Pressable
            style={[styles.actionBtn, (importing || !importCode.trim()) && { opacity: 0.5 }]}
            disabled={importing || !importCode.trim()}
            onPress={runImport}
          >
            <Text style={styles.actionText}>{importing ? 'Importing…' : 'Import'}</Text>
          </Pressable>
        </View>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>About</Text>
        <View style={styles.row}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Version</Text>
            <Text style={styles.hint}>Current JS bundle (OTA-updated)</Text>
          </View>
          <Text style={styles.versionValue}>{APP_VERSION}</Text>
        </View>
        <Pressable
          style={styles.row}
          onPress={() => Linking.openURL(REPO_URL).catch(() => {})}
        >
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Source code</Text>
            <Text style={styles.hint}>Open source (MIT), audit it or self-host</Text>
          </View>
          <Text style={styles.linkValue}>{REPO_LABEL} ›</Text>
        </Pressable>
        <Pressable
          style={styles.row}
          onPress={() => {
            resetTips();
            Alert.alert('Tips', 'The tips will show again as you visit Scenes, Sites, Edge and the player.');
          }}
        >
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Show tips again</Text>
            <Text style={styles.hint}>The short hints that point at buttons the first time you see them</Text>
          </View>
          <Text style={styles.linkValue}>›</Text>
        </Pressable>
      </View>
    </ScrollView>
  );
}

// Publiczne repo OSS (zgłoszenie usera 4c5066b8: "no source code repo linked").
// Sygnał zaufania dla sideloadowanej apki 18+: audyt kodu / self-host / kontrybucja.
// Self-hosted Forgejo (git.goon-foss.org), GitHub goon-foss/goon was soft-banned
// (flag abuse on the resolve-stream language, not DMCA; appeal ignored). Self-host =
// zero ban risk + fits the project's self-hosted ethos. Migrated 2026-06-26.
const REPO_URL = 'https://git.goon-foss.org/goon-foss/goon';
const REPO_LABEL = 'git.goon-foss.org';

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: theme.bg },
  center: { flex: 1, backgroundColor: theme.bg, alignItems: 'center', justifyContent: 'center' },
  section: {
    backgroundColor: theme.card,
    marginHorizontal: 14,
    marginTop: 14,
    padding: 16,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: theme.border,
  },
  sectionTitle: {
    color: theme.fg,
    fontSize: 13,
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
    marginBottom: 10,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 8,
  },
  label: { color: theme.fg, fontSize: 15, fontWeight: '600' },
  hint: { color: theme.muted, fontSize: 12, marginTop: 2 },
  supporterLine: { color: theme.accentSecondary, fontSize: 14, fontWeight: '700', marginTop: 10 },
  actionBtn: {
    marginTop: 12,
    paddingVertical: 12,
    paddingHorizontal: 16,
    borderRadius: 10,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
    alignItems: 'center',
  },
  actionText: { color: theme.accentText, fontSize: 14, fontWeight: '600' },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 10 },
  chip: {
    paddingVertical: 8,
    paddingHorizontal: 14,
    borderRadius: 999,
    backgroundColor: theme.bgElevated,
    borderWidth: 1,
    borderColor: theme.border,
  },
  chipActive: { backgroundColor: theme.accent, borderColor: theme.accentText },
  versionValue: { color: theme.fg, fontSize: 15, fontWeight: '700', fontVariant: ['tabular-nums'] },
  linkValue: { color: theme.accentText, fontSize: 15, fontWeight: '700' },
  codeInput: {
    backgroundColor: theme.card,
    borderColor: theme.borderStrong,
    borderWidth: 1,
    borderRadius: 8,
    color: theme.fg,
    fontSize: 13,
    paddingHorizontal: 12,
    paddingVertical: 10,
    marginTop: 8,
    marginBottom: 10,
  },
  chipText: { color: theme.muted, fontSize: 13 },
  chipTextActive: { color: '#fff', fontWeight: '700' },
});
