// Pomiar czasu w apce przez Sentry (24.11.2026).
//
// tracesSampleRate 0.1 bylo ustawione od dawna, ale bez integracji nawigacji SDK nie tworzylo
// zadnej transakcji: przez 14 dni Sentry nie dostal ani jednego pomiaru z telefonu. Teraz
// kazde przejscie miedzy ekranami to transakcja (z czasem do pierwszego wyswietlenia ekranu,
// a pierwsza z nich niesie start apki), a w niej zapytania do naszego API.
//
// Prywatnosc:
//  - naglowki sentry-trace i baggage tylko do naszego API. Domyslnie SDK doklejalo je do
//    KAZDEGO zapytania (`/.*/`), takze do stron tubow i hosterow, ktore telefon pobiera sam
//    (resolvery), czyli wysylalo im klucz publiczny i wersje apki;
//  - spany zapytan tylko dla naszego API (adresy stron tubow to historia ogladania);
//  - bez zapytania w adresie (wyszukiwane frazy), zostaje sciezka z identyfikatorami;
//  - parametry ekranow SDK i tak pomija (route.params).
import * as Sentry from '@sentry/react-native';

const OUR_API = /^https:\/\/api\.goon-foss\.org(\/|$)/;

export const sentryNavigation = Sentry.reactNavigationIntegration({
  enableTimeToInitialDisplay: true,
  ignoreEmptyBackNavigationTransactions: true,
});

export const sentryTracingOptions = {
  // Tekst, nie RegExp: opcje ida tez do natywnego SDK Androida, a RegExp przez ta granice nie
  // przechodzi i start Sentry padal po cichu (sprawdzone na emulatorze 24.11.2026). W JS tekst
  // dziala jak "adres zawiera".
  tracePropagationTargets: ['api.goon-foss.org'],
  integrations: [
    sentryNavigation,
    Sentry.reactNativeTracingIntegration({
      shouldCreateSpanForRequest: (url: string) => OUR_API.test(url),
    }),
  ],
};

function stripQuery(value: unknown): unknown {
  return typeof value === 'string' ? value.replace(/\?[^\s]*/, '') : value;
}

/** Usuwa zapytania z adresow w spanach (frazy wyszukiwania, filtry). */
export function scrubTransaction<T extends { spans?: Array<{ description?: string; data?: Record<string, unknown> }> }>(
  event: T,
): T {
  for (const span of event.spans ?? []) {
    if (span.description) span.description = stripQuery(span.description) as string;
    if (span.data) {
      for (const key of ['url', 'http.url', 'http.query', 'http.fragment']) {
        if (key in span.data) {
          if (key === 'http.query' || key === 'http.fragment') delete span.data[key];
          else span.data[key] = stripQuery(span.data[key]);
        }
      }
    }
  }
  return event;
}
