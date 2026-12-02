// Krotszy tytul rozdzialu (26.11.2026). Strony podaja "2.2 . Breaking Boundaries - Chapter 2
// Part 2 [MandoLogica]": numer z listy, tytul komiksu i artysta w nawiasie sa juz na ekranie.
export function shortChapterTitle(title: string | null | undefined, comicTitle: string, position: number): string {
  if (!title) return `Chapter ${position + 1}`;
  let t = title.replace(/^\s*[\d.]+[a-z]?\s*\.\s+/i, '');
  const core = comicTitle.replace(/\s*[[(].*$/, '').trim();
  if (core && t.toLowerCase().startsWith(core.toLowerCase())) {
    t = t.slice(core.length).replace(/^\s*[-:|]\s*/, '');
  }
  t = t.replace(/\s*\[[^\]]*\]\s*$/, '').trim();
  return t || `Chapter ${position + 1}`;
}
