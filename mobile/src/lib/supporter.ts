import { useQuery } from '@tanstack/react-query';
import { ApiError } from '../api';
import { useClient } from '../ClientContext';
import type { SupporterPlan, SupporterStatus } from '../types';

export const SUPPORTER_KEY = ['supporter'] as const;

/**
 * Status wspierajacego tego urzadzenia. Gdy zapytanie pada (wlasny serwer bez tego endpointu,
 * brak sieci), `data` zostaje puste, a wpis w Ustawieniach i ekran sie nie pokazuja.
 */
export function useSupporter() {
  const client = useClient();
  return useQuery<SupporterStatus>({
    queryKey: SUPPORTER_KEY,
    queryFn: () => client.getSupporter(),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** Ekran i wpis pokazujemy, gdy serwer je wlaczyl albo urzadzenie juz ma status. */
export function supporterVisible(s: SupporterStatus | undefined): boolean {
  return !!s && (s.enabled || s.active);
}

/** Kod synchronizacji to id urzadzenia: 32 znaki hex. Kod wspierajacego ma inny alfabet
 *  i 12 znakow, wiec jedno pole przyjmuje oba bez pytania, ktory to. */
export function looksLikeSyncCode(raw: string): boolean {
  return /^[0-9a-f]{32}$/i.test(raw.trim());
}

/** Tekst bledu z odpowiedzi backendu (`{"detail": "..."}`), a gdy go nie ma: `fallback`. */
export function supporterErrorText(e: unknown, fallback: string): string {
  if (e instanceof ApiError && [404, 409, 410, 429, 502, 503].includes(e.status)) {
    try {
      const detail = JSON.parse(e.message.replace(/^\d+:\s*/, ''))?.detail;
      // "Not Found" to odpowiedz serwera bez tego endpointu, nie tekst dla czlowieka.
      if (typeof detail === 'string' && detail && detail !== 'Not Found') return detail;
    } catch {
      // odpowiedz bez JSON-a (proxy po drodze): zostaje fallback
    }
  }
  return fallback;
}

export function planTitle(p: SupporterPlan): string {
  if (p.days == null) return 'Lifetime';
  if (p.days === 365) return '1 year';
  return `${p.days} days`;
}

export function planNote(p: SupporterPlan): string {
  if (p.days == null) return 'Pay once, keep it for good';
  if (p.id === 'year_plus') return 'Same extras, covers more of the server bill';
  return 'Covers your share of the server';
}

export function planPrice(p: SupporterPlan): string {
  return `$${Number.isInteger(p.usd) ? p.usd : p.usd.toFixed(2)}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "16 Nov 2027". Bez Intl, bo Hermes na starszych Androidach formatuje daty po swojemu. */
export function formatUntil(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

/** Jedna linia o statusie: do Ustawien i na gore ekranu. */
export function statusLine(s: SupporterStatus): string {
  if (!s.active) return '';
  return s.lifetime ? 'Lifetime supporter' : `Supporter until ${formatUntil(s.until)}`;
}

/** Stany platnosci, po ktorych nie ma juz na co czekac. */
export const PAYMENT_ENDED = new Set(['expired', 'failed', 'refunded', 'amount_mismatch', 'provider_error']);

export function paymentText(status: string): string {
  switch (status) {
    case 'created':
    case 'waiting':
      return 'Waiting for your payment. Finish it in the browser, then come back here.';
    case 'confirming':
    case 'confirmed':
    case 'sending':
      return 'Payment seen. Waiting for the network to confirm it, this can take a few minutes.';
    case 'partially_paid':
      return 'The amount received is lower than the price. Send the rest from the same payment page.';
    case 'expired':
      return 'The payment page expired before anything arrived. Start again when you are ready.';
    case 'failed':
    case 'refunded':
    case 'provider_error':
      return 'The payment did not go through, so nothing was activated.';
    case 'amount_mismatch':
      return 'The amount received does not match the plan. Use the bug button to tell us and we will sort it out by hand.';
    default:
      return 'Checking the payment.';
  }
}
