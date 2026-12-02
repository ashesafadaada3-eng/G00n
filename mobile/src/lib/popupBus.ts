/**
 * Mini szyna zdarzen miedzy popupami montowanymi nad nawigacja (App.tsx).
 * WhatsNewModal po zamknieciu woła `emitWhatsNewClosed()`, SurveyModal czeka na to,
 * zeby dwa popupy nie wyskoczyly jeden na drugim przy tym samym uruchomieniu.
 * Zero zaleznosci, listenerzy w module scope.
 */
type Listener = () => void;

const whatsNewClosed = new Set<Listener>();

export function onWhatsNewClosed(cb: Listener): () => void {
  whatsNewClosed.add(cb);
  return () => whatsNewClosed.delete(cb);
}

export function emitWhatsNewClosed(): void {
  whatsNewClosed.forEach((cb) => cb());
}

// Ktore popupy sa teraz otwarte (2026-11-02). Podpowiedzi (lib/tips.tsx) czekaja, az
// zadnego nie bedzie, zeby karta nie wyskoczyla pod "What's new" albo ankieta.
const openPopups = new Set<string>();
const popupsChanged = new Set<Listener>();

export function setPopupOpen(key: string, open: boolean): void {
  const had = openPopups.has(key);
  if (open) openPopups.add(key);
  else openPopups.delete(key);
  if (had !== open) popupsChanged.forEach((cb) => cb());
}

export function anyPopupOpen(): boolean {
  return openPopups.size > 0;
}

export function onPopupsChange(cb: Listener): () => void {
  popupsChanged.add(cb);
  return () => popupsChanged.delete(cb);
}
