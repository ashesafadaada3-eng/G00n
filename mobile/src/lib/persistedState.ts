// Stan ekranu zapamietywany miedzy sesjami (prosba z apki 2026-09-02: filtry znikaly
// po zamknieciu apki). SecureStore, bo to jedyny magazyn w projekcie; wartosc to JSON.
//
// Dwie zasady:
// 1. Zapis dopiero PO wczytaniu. Inaczej pierwszy render z domyslna wartoscia nadpisalby
//    to, co user zapisal wczesniej, zanim odczyt zdazyl wrocic.
// 2. Odczyt scalany z domyslnymi (`{...defaults, ...saved}`), zeby nowe pole dodane w
//    kolejnej wersji dostalo swoja wartosc domyslna, a nie `undefined`.
//
// SecureStore na Androidzie ostrzega powyzej ~2 KB na klucz. Filtry to kilkaset bajtow,
// ale przy bardzo dlugiej liscie tagow zapis moze sie nie udac; wtedy zostaje stan w
// pamieci, a blad jest polykany, bo utrata zapamietanego filtra to nie powod, zeby
// wywracac ekran.
import * as SecureStore from 'expo-secure-store';
import React from 'react';

const PREFIX = 'persisted_v1_';

// Kopie tego samego klucza zamontowane naraz (Edge pod profilem tworcy, oba czytaja
// 'swipe_prefs') dostaja zmiane od razu. Bez tego kazda trzymala wlasna wartosc, a ta,
// ktora zapisala ostatnia, cofala zmiane drugiej (dzwiek w profilu vs w Edge, 2026-10-21).
type Listener = (value: object, from: symbol) => void;
const listeners = new Map<string, Set<Listener>>();
// Ostatnia wartosc w pamieci: nowo zamontowana kopia bierze ja zamiast odczytu z SecureStore,
// bo zapis innej kopii mogl jeszcze nie dojsc (zapis jest asynchroniczny).
const latest = new Map<string, object>();

function keyFor(name: string): string {
  // SecureStore przyjmuje tylko [A-Za-z0-9._-]; dwukropki i spacje odpadaja.
  return PREFIX + name.replace(/[^A-Za-z0-9._-]/g, '_');
}

export function usePersistedState<T extends object>(
  name: string,
  defaults: T,
): [T, React.Dispatch<React.SetStateAction<T>>, boolean] {
  const [value, setValue] = React.useState<T>(defaults);
  const [hydrated, setHydrated] = React.useState(false);
  const key = keyFor(name);
  const self = React.useRef(Symbol(key)).current;
  const valueRef = React.useRef(value);
  valueRef.current = value;

  React.useEffect(() => {
    const onChange: Listener = (next, from) => {
      if (from === self || JSON.stringify(next) === JSON.stringify(valueRef.current)) return;
      setValue(next as T);
      setHydrated(true);
    };
    let set = listeners.get(key);
    if (!set) listeners.set(key, (set = new Set()));
    set.add(onChange);
    return () => {
      set!.delete(onChange);
    };
  }, [key, self]);

  React.useEffect(() => {
    let cancelled = false;
    const mem = latest.get(key);
    if (mem) {
      setValue({ ...defaults, ...mem });
      setHydrated(true);
      return;
    }
    (async () => {
      try {
        const raw = await SecureStore.getItemAsync(key);
        // Inna kopia mogla w tym czasie zmienic wartosc (i przyslac ja nam): wtedy wygrywa
        // pamiec, odczyt z SecureStore bylby starszy.
        const saved = latest.get(key) ?? (raw ? JSON.parse(raw) : null);
        if (!cancelled && saved && typeof saved === 'object') setValue({ ...defaults, ...saved });
      } catch {
        // uszkodzony zapis albo brak SecureStore: zostaja domyslne
      } finally {
        if (!cancelled) setHydrated(true);
      }
    })();
    return () => {
      cancelled = true;
    };
    // `defaults` to stala modulu, `key` zmienia sie tylko z sekcja ekranu.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  React.useEffect(() => {
    if (!hydrated) return;
    latest.set(key, value);
    SecureStore.setItemAsync(key, JSON.stringify(value)).catch(() => {});
    for (const l of listeners.get(key) ?? []) l(value, self);
  }, [key, value, hydrated, self]);

  return [value, setValue, hydrated];
}
