import * as SecureStore from 'expo-secure-store';
import * as LocalAuthentication from 'expo-local-authentication';

const PIN_KEY = 'goon.applock.pin';
const ENABLED_KEY = 'goon.applock.enabled';
const BIO_KEY = 'goon.applock.bio_enabled';
const TIMEOUT_KEY = 'goon.applock.timeout_seconds';

export const DEFAULT_TIMEOUT_SECONDS = 60;

export interface AppLockSettings {
  enabled: boolean;
  bioEnabled: boolean;
  timeoutSeconds: number;
  hasPin: boolean;
}

export async function getSettings(): Promise<AppLockSettings> {
  const [enabled, bio, timeout, pin] = await Promise.all([
    SecureStore.getItemAsync(ENABLED_KEY),
    SecureStore.getItemAsync(BIO_KEY),
    SecureStore.getItemAsync(TIMEOUT_KEY),
    SecureStore.getItemAsync(PIN_KEY),
  ]);
  const t = timeout ? parseInt(timeout, 10) : DEFAULT_TIMEOUT_SECONDS;
  return {
    enabled: enabled === '1',
    bioEnabled: bio === '1',
    timeoutSeconds: Number.isFinite(t) ? t : DEFAULT_TIMEOUT_SECONDS,
    hasPin: !!pin,
  };
}

export async function setEnabled(v: boolean): Promise<void> {
  await SecureStore.setItemAsync(ENABLED_KEY, v ? '1' : '0');
}

export async function setBioEnabled(v: boolean): Promise<void> {
  await SecureStore.setItemAsync(BIO_KEY, v ? '1' : '0');
}

export async function setTimeoutSeconds(s: number): Promise<void> {
  await SecureStore.setItemAsync(TIMEOUT_KEY, String(Math.max(0, Math.floor(s))));
}

export async function setPin(pin: string): Promise<void> {
  if (!/^\d{4,8}$/.test(pin)) throw new Error('PIN must be 4-8 digits');
  await SecureStore.setItemAsync(PIN_KEY, pin);
}

export async function verifyPin(pin: string): Promise<boolean> {
  const stored = await SecureStore.getItemAsync(PIN_KEY);
  return stored !== null && stored === pin;
}

/** Dlugosc zapisanego PIN-u (4-8). Ekran blokady sprawdza dopiero po tylu cyfrach:
 *  wczesniej sprawdzal po 4 i czyscil pole, wiec PIN z 5-8 cyfr nie dal sie wpisac. */
export async function getPinLength(): Promise<number | null> {
  const stored = await SecureStore.getItemAsync(PIN_KEY);
  return stored ? stored.length : null;
}

export async function clearPin(): Promise<void> {
  await SecureStore.deleteItemAsync(PIN_KEY);
}

export async function biometricAvailable(): Promise<boolean> {
  const hw = await LocalAuthentication.hasHardwareAsync();
  if (!hw) return false;
  const enrolled = await LocalAuthentication.isEnrolledAsync();
  return enrolled;
}

/** Czy telefon ma jakakolwiek blokade (odcisk, twarz albo PIN/wzor ekranu). */
export async function ownerAuthAvailable(): Promise<boolean> {
  try {
    const level = await LocalAuthentication.getEnrolledLevelAsync();
    return level !== LocalAuthentication.SecurityLevel.NONE;
  } catch {
    return false;
  }
}

/**
 * Potwierdzenie, ze to wlasciciel telefonu: odcisk albo blokada ekranu Androida.
 * Do resetu zapomnianego PIN-u (zgloszenie a8d85930: odblokowanie palcem dzialalo, ale
 * zmiana albo wylaczenie PIN-u wymagaly starego, ktorego user nie pamietal).
 */
export async function authenticateOwner(): Promise<boolean> {
  try {
    const res = await LocalAuthentication.authenticateAsync({
      promptMessage: 'Confirm it is you',
      disableDeviceFallback: false,
    });
    return res.success;
  } catch {
    return false;
  }
}

export async function authenticateBiometric(): Promise<boolean> {
  const res = await LocalAuthentication.authenticateAsync({
    promptMessage: 'Unlock Goon',
    cancelLabel: 'Use PIN',
    disableDeviceFallback: true,
  });
  return res.success;
}
