/**
 * Strona tube'a pobierana na telefonie, gdy Cloudflare nie wpuszcza serwera.
 *
 * perverzija i supjav blokują IP VPS-a; do 2026-10-20 backend omijał to tylko przez
 * Bright Data, a po rotacji hasła obie strony przez dobę nie grały. Teraz backend, gdy nie
 * dostanie strony, oddaje 428 z jej adresem (`need_page_html`). Telefon pobiera ją sam
 * (domowe IP przechodzi wyzwanie) i odsyła HTML do tego samego resolve, parser zostaje
 * na serwerze. Wzór z AIO Streamera (jadx, v6.7.1): ukryty WebView, outerHTML, gdy
 * strona przestała być ekranem Cloudflare.
 *
 * Najpierw zwykły fetch (szybko, bez WebView), dopiero gdy dostanie wyzwanie, ukryty
 * WebView. Test na emulatorze 2026-10-20: fetch z domowego IP przechodzi obie strony
 * (0,4-0,7 s), WebView przechodzi perverzija (ok. 7 s), a na supjav dostaje interaktywne
 * pole "Verify you are human", którego sam nie przejdzie; fetch jest więc główną drogą. Host musi być zamontowany w drzewie (App.tsx), bo WebView rysuje się tylko
 * wewnątrz widoku.
 */
import React from 'react';
import { View } from 'react-native';
import { WebView, type WebViewMessageEvent } from 'react-native-webview';

const UA =
  'Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36';
const FETCH_TIMEOUT_MS = 10000;
// Interaktywne pole Cloudflare (supjav w WebView na emulatorze 2026-10-20) samo nie zniknie,
// wiec nie trzymamy uzytkownika dluzej: po tym czasie resolve konczy sie "Try again".
const WEBVIEW_TIMEOUT_MS = 15000;

/** Te same znaczniki co w AIO: ekran wyzwania albo blokady Cloudflare. */
export function isChallengePage(html: string): boolean {
  const s = html.toLowerCase();
  return (
    s.includes('just a moment') ||
    s.includes('attention required! | cloudflare') ||
    s.includes('cf-chl-') ||
    s.includes('cloudflare ray id')
  );
}

type Job = {
  url: string;
  /** Losowy znacznik zadania, wraca w wiadomosci z wstrzyknietego skryptu. */
  nonce: string;
  resolve: (html: string) => void;
  reject: (e: Error) => void;
};

let queue: Job[] = [];
let notifyHost: (() => void) | null = null;

async function plainFetch(url: string): Promise<string | null> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      headers: { 'User-Agent': UA, Accept: 'text/html,application/xhtml+xml' },
      signal: ctrl.signal,
    });
    if (!res.ok) return null;
    const html = await res.text();
    return html.length > 2000 && !isChallengePage(html) ? html : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/** HTML strony z telefonu. Rzuca, gdy ani fetch, ani WebView nie przeszły wyzwania. */
export async function fetchPageHtml(url: string): Promise<string> {
  const direct = await plainFetch(url);
  if (direct) return direct;
  if (!notifyHost) throw new Error('page fetcher not mounted');
  // Litery i cyfry, wiec wklejenie do skryptu nizej jest bezpieczne.
  const nonce = Math.random().toString(36).slice(2) + Date.now().toString(36);
  return new Promise<string>((resolve, reject) => {
    queue.push({ url, nonce, resolve, reject });
    notifyHost?.();
  });
}

// Co sekundę po załadowaniu: gdy dokument jest gotowy i to już nie ekran Cloudflare,
// oddaj cały HTML. Wyzwanie samo przeładowuje stronę, wtedy skrypt startuje od nowa.
// `ReactNativeWebView.postMessage` widza tez ramki z reklamami, a HTML idzie do resolve
// na serwer; tylko nasz skrypt zna znacznik zadania (przeglad kodu 2.11.2026).
function injectedFor(nonce: string): string {
  return `
(function() {
  var sent = false;
  function check() {
    if (sent || document.readyState !== 'complete') return;
    var h = document.documentElement.outerHTML || '';
    var s = h.toLowerCase();
    if (s.indexOf('just a moment') >= 0 || s.indexOf('cf-chl-') >= 0 ||
        s.indexOf('attention required! | cloudflare') >= 0 || s.indexOf('cloudflare ray id') >= 0) return;
    sent = true;
    window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'page_html', nonce: '${nonce}', html: h }));
  }
  setInterval(check, 1000);
})();
true;
`;
}

export function PageHtmlFetcherHost() {
  const [job, setJob] = React.useState<Job | null>(null);

  React.useEffect(() => {
    notifyHost = () => setJob((cur) => cur ?? queue.shift() ?? null);
    notifyHost();
    return () => {
      notifyHost = null;
    };
  }, []);

  const finish = React.useCallback((j: Job, html: string | null) => {
    if (html) j.resolve(html);
    else j.reject(new Error('page fetch timed out'));
    setJob(queue.shift() ?? null);
  }, []);

  React.useEffect(() => {
    if (!job) return;
    const timer = setTimeout(() => finish(job, null), WEBVIEW_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [job, finish]);

  if (!job) return null;
  let host = '';
  try {
    host = new URL(job.url).hostname;
  } catch {
    // zły adres: WebView i tak nic nie załaduje, timeout zamknie zadanie
  }
  return (
    <View
      pointerEvents="none"
      style={{ position: 'absolute', width: 1, height: 1, opacity: 0, left: 0, top: 0 }}
    >
      <WebView
        key={job.url}
        source={{ uri: job.url }}
        injectedJavaScript={injectedFor(job.nonce)}
        javaScriptEnabled
        domStorageEnabled
        sharedCookiesEnabled
        thirdPartyCookiesEnabled
        mediaPlaybackRequiresUserAction
        // Reklamy na stronie potrafią przekierować całe okno; zostajemy na hoście
        // strony (wyzwanie Cloudflare też jest pod nim, w /cdn-cgi/).
        onShouldStartLoadWithRequest={(req) => {
          if (!req.isTopFrame) return true;
          try {
            return new URL(req.url).hostname === host;
          } catch {
            return false;
          }
        }}
        onMessage={(e: WebViewMessageEvent) => {
          try {
            const msg = JSON.parse(e.nativeEvent.data);
            if (msg?.type === 'page_html' && msg.nonce === job.nonce && typeof msg.html === 'string') {
              finish(job, msg.html);
            }
          } catch {
            // nie nasza wiadomość
          }
        }}
        style={{ width: 1, height: 1 }}
      />
    </View>
  );
}
