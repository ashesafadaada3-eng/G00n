// Rodzina DoodStreama (playmogo, dood*, myvidplay, doply): INJECTED_JS ich omija, zeby nie
// ruszac Turnstile. Ale po przejsciu wyzwania nad playerem zostaja warstwy sieci
// reklamowej: pelnoekranowy div fixed z z-index 2147463647 i opacity 0.01 (#d2bkrbp) plus
// iframe sandbox srcdoc z reklama. Kazde stukniecie trafia w nie, a nie w przycisk play.
// W zwyklej przegladarce pierwszy klik otwiera popunder i warstwa znika; u nas okna sa
// zablokowane (setSupportMultipleWindows=false), wiec warstwa zostawala na zawsze i film
// „nie gral" (zgloszenia e9fc12e8 i 1278eb49, diagnoza devtools 2026-09-14: video mialo
// juz src z cloudatacdn, readyState 0, trzy stukniecia bez efektu).
//
// Zdejmujemy tylko warstwy, ktore NIE sa Cloudflare (iframe challenges.cloudflare zostaje):
// fixed + z-index > 100000 i (prawie niewidoczne, albo iframe reklamowy, albo duze).
// Uruchamiane PO zaladowaniu strony (injectedJavaScript), co 700 ms, bo warstwy sa
// dokladane pozniej przez skrypty reklam.
export const DOOD_OVERLAY_JS = `
(function () {
  try {
    if (!/v[i1]k[i1]ngf[i1]le\\.|playmogo\\.|dood|d0000d|dooood|do0od|do7go|ds2play|doply\\.|myvidplay\\./i.test(location.hostname)) return;
    var isCf = function (el) {
      try {
        if ((el.src || '').indexOf('challenges.cloudflare') >= 0) return true;
        if (el.querySelector && el.querySelector('iframe[src*="challenges.cloudflare"]')) return true;
      } catch (e) {}
      return false;
    };
    var sweep = function () {
      var els = document.querySelectorAll('div,iframe,a,span');
      for (var i = 0; i < els.length; i++) {
        var el = els[i];
        var s = getComputedStyle(el);
        if (s.position !== 'fixed') continue;
        var z = parseInt(s.zIndex || '0', 10);
        if (!(z > 100000)) continue;
        if (isCf(el)) continue;
        // Kazda warstwa fixed z takim z-indexem, ktora nie jest Cloudflare, to lapacz
        // klikniec sieci reklamowej: pelnoekranowy div opacity 0.01, iframe sandbox z
        // reklama albo pusty przezroczysty kwadrat 80x80 polozony DOKLADNIE na przycisku
        // play (diagnoza devtools 2026-09-14). Player hostera (video.js) nie uzywa fixed.
        var adFrame = el.tagName === 'IFRAME' && (el.hasAttribute('srcdoc') || el.hasAttribute('sandbox'));
        el.style.setProperty('pointer-events', 'none', 'important');
        if (adFrame) { try { el.remove(); } catch (e) {} }
      }
    };
    sweep();
    setInterval(sweep, 700);
  } catch (e) {}
})();
true;
`;

// Ad-network domains, block at subframe load + match w INJECTED_JS adblock.
// Sync z app/extractors/tubes/_embed_iframe.py:AD_DOMAIN_RE.
export const AD_HOSTS = [
  'hoirms.com', 'propellerads.com', 'popads.net', 'popcash.net', 'trafficstars.com',
  'exoclick.com', 'adsterra.com', 'happyleafmotion.com', 'adskeeper.com',
  'hilltopads.com', 'juicyads.com', 'trafficjunky.net', 'adblade.com',
  'mavrtracktor.com', 'adtng.com', 'bluetrafficstream.com', 'smartpop.io',
  'mypornclub.com', 'cdntrafficstars.com', 'trafficfactory.biz', 'popcrn.com',
  'popmyads.com', 'adcash.com', 'chaturbate.com', 'stripchat.com', 'streamate.com',
  'willingcease.com', 'doubleclick.net', 'googlesyndication.com',
  'google-analytics.com', 'googletagmanager.com',
  'traffichaus.com', 'plugrush.com', 'clickadu.com',
  'redirectvoluum.com', 'clickaine.com', 'hilltopads.net', 'popshq.com',
  // Wideo reklam tsyndicate (VAST -> sacdnssedge .mp4): na stronie skasowanego filmu fpoxxx
  // bylo jedynym wideo i gralo jako scena (zgloszenie 1ee12943, 2026-10-12).
  'sacdnssedge.com',
];

// JS injected do embed page. Robi 3 rzeczy:
//
//  1. **Adblock**: zatrzymuje `window.open`, klikalne linki z `target=_blank`, dynamiczne
//     iframe ad-overlays. Hostery jak xtremestream/playmogo używają "click-to-play" tricku
//     gdzie pierwszy tap na video idzie do reklamy (popunder), nie do play.
//  2. **Auto-extract**: hookuje `XMLHttpRequest.open` + `fetch()` + sondowanie `<video>.src`
//     żeby wyciągnąć finalny m3u8/mp4 URL. Gdy znajdzie, posyła do RN przez postMessage,
//     RN pokazuje banner "Otwórz w native playerze" który robi nav.replace na ExoPlayer.
//  3. **Auto-tap**: po załadowaniu, klika programowo na <video> + .play(), pomija ekran
//     "tap to play" reklamowego overlaya.
//
// Kontekst: WebView (Chrome engine) jest jedyną drogą dla CF-WAF-blocked hosterów (perverzija
// → xtremestream.xyz, watchporn → playmogo). Apka porn-app robi dokładnie to samo, embed
// JS hostera zna m3u8 URL bo Chrome JA3 pasuje, a ExoPlayer w naszej apce nie.
// Tryb "w stronie" (lib/pageMode.ts): doklejane PRZED INJECTED_JS.
// - Dzwiek od razu: blokada wyciszenia do pierwszego gestu jest po to, zeby nie bylo slychac
//   strony w trakcie wyciagania adresu, a tu strona gra sama.
// - canPlayType('...mpegurl') zwraca pusto. WebView odpowiada "maybe", ale HLS wprost w <video>
//   nie zagra (MEDIA_ERR_SRC_NOT_SUPPORTED, porndoe 2026-10-12). Na pusto strona bierze wlasne
//   hls.js przez MediaSource i gra.
// - Jedno zgloszenie do aplikacji, gdy film faktycznie idzie. Reklamy przed filmem (30 s)
//   i podglady (kilka sekund) tez sa <video>, wiec liczy sie tylko dluzszy niz minuta.
//   'timeupdate' nie babelkuje, stad nasluch w fazie capture na dokumencie. W tym momencie
//   wlaczamy dzwiek: strona startuje wyciszona (autoplay), a WebView ma
//   mediaPlaybackRequiresUserAction={false}, wiec odciszenie bez gestu nie pauzuje filmu.
export const IN_PAGE_JS = `
window.__goonInPage = true;
window.__goonUserGestured = true;
(function () {
  try {
    var cpt = HTMLMediaElement.prototype.canPlayType;
    HTMLMediaElement.prototype.canPlayType = function (t) {
      if (/mpegurl/i.test(String(t || ''))) return '';
      return cpt.call(this, t);
    };
  } catch (x) {}
  document.addEventListener('timeupdate', function (e) {
    try {
      var v = e.target;
      if (window.__goonPlayingSent || !v || v.tagName !== 'VIDEO' || v.paused) return;
      if (!(v.duration >= 60) || v.currentTime < 2 || !window.ReactNativeWebView) return;
      window.__goonPlayingSent = true;
      try { if (v.muted) v.muted = false; if (!(v.volume > 0)) v.volume = 1; } catch (x) {}
      window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'page_playing' }));
    } catch (x) {}
  }, true);
})();
`;

// Sam wykrywacz grania w stronie, bez zmian w zachowaniu (IN_PAGE_JS wylacza HLS i wlacza
// dzwiek, wiec nie nadaje sie do kazdej strony). Film od 60 s, ktory gra 2 s, to nie
// reklama: strona sama zagrala, czyli sukces drogi przez WebView (telemetria 22.11.2026).
export const PAGE_PLAYING_JS = `
(function () {
  try {
    if (window.__goonInPage) return;
    document.addEventListener('timeupdate', function (e) {
      try {
        var v = e.target;
        if (window.__goonPagePlayingSent || !v || v.tagName !== 'VIDEO' || v.paused) return;
        if (!(v.duration >= 60) || v.currentTime < 2 || !window.ReactNativeWebView) return;
        window.__goonPagePlayingSent = true;
        window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'page_playing' }));
      } catch (x) {}
    }, true);
  } catch (x) {}
})();
`;

export const INJECTED_JS = `
(function() {
  if (window.__goonPatched) return;
  window.__goonPatched = true;

  // -- 0. vikingfile: STRONA PLIKU, nie goly odtwarzacz. Galaxyporn przeniosl tam swoj
  //       katalog. Serwis rotuje domena (vikingfile.com oddaje 302 na vik1ngfile.site,
  //       od ok. 20.11.2026 na vik1ngf1le.online), stad wzorzec z i albo 1 w kazdym
  //       miejscu. Stary wzorzec vik[i1]ngfile nie lapal nowej domeny: skrypt bral reklame za
  //       film i od 20.11 wieczorem galaxyporn nie zagral ani razu (zgloszenie 6ac3079f).
  //
  //       Robimy tu TYLKO trzy rzeczy: podswietlamy i przewijamy do ramki z
  //       zabezpieczeniem, meldujemy aplikacji, ze strona czeka na klikniecie, oraz
  //       podsluchujemy POST zwracajacy bezposredni link. NICZEGO nie chowamy: pierwsza
  //       wersja chowala oprawe strony i przy nierenderujacym sie widgecie zostawal
  //       czarny ekran, gorzej niz przed zmiana.
  //
  //       Host sprawdzamy NA POCZATKU i wychodzimy POZA blokiem try. Wczesniej wyjscie
  //       siedzialo w tym samym try co oswajanie strony, a skrypt rusza, zanim powstanie
  //       <html>: appendChild na null rzucal, catch polykal blad i omijal return. Na
  //       vikingfile szedl wiec caly skrypt ponizej, a podsluch fetch bral zapytanie
  //       reklamy Adcash (adexchangerapid.com/...&cbtitle=<nazwa pliku>.mp4) za film.
  //       Telemetria: ~155 bledow "None of the available extractors" i ~50 "adexchangerapid"
  //       tygodniowo, polowa odtworzen galaxyporn. Dowod z emulatora 2026-10-02.
  var goonTurnstileHost = false;
  try {
    goonTurnstileHost = /v[i1]k[i1]ngf[i1]le\\.|playmogo\\.|dood|d0000d|dooood|do0od|do7go|ds2play|doply\\.|myvidplay\\./i.test(location.hostname);
  } catch (e) {}
  try {
    if (/v[i1]k[i1]ngf[i1]le\\./i.test(location.hostname)) {
      // UWAGA: NIE chowamy tu reszty strony. Pierwsza wersja robila dokladnie to i user
      // dostawal CZARNY EKRAN zamiast pustej strony, bo gdy widget zabezpieczenia sie nie
      // wyrenderuje, na czarnym tle nie zostaje juz nic. Gorsze niz stan wyjsciowy. Teraz
      // tylko podswietlamy wlasciwe miejsce i przewijamy do niego, wiec najgorszy przypadek
      // to normalna strona hostera, czyli to, co user widzial przed ta zmiana.
      var vkSent = false;
      var vkSendUrl = function(u) {
        if (vkSent || !/^https?:/i.test(u || '') || !window.ReactNativeWebView) return;
        vkSent = true;
        window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'video_url', url: u }));
      };
      var vkCss = document.createElement('style');
      vkCss.textContent = [
        '#captcha-download{outline:2px solid #e05a6d!important;border-radius:10px!important;',
        'padding:14px!important;margin:12px auto!important;max-width:520px!important}',
        '#goon-vk-hint{color:#e05a6d;font:600 15px system-ui,sans-serif;text-align:center;',
        'padding:8px 0}',
      ].join('');
      var vkScrolled = false;
      var vkReady = function() {
        // Styl dokladamy dopiero tutaj: na starcie skryptu nie ma jeszcze ani <head>,
        // ani <html> (patrz komentarz przy goonTurnstileHost).
        if (!vkCss.parentNode) {
          var vkRoot = document.head || document.documentElement;
          if (vkRoot) vkRoot.appendChild(vkCss);
        }
        // Zapas dla podsluchu nizej: strona sama wpisuje link do <video>, gdy to plik wideo.
        var vkVideo = document.querySelector('video');
        if (vkVideo && /^https?:/i.test(vkVideo.src || '')) vkSendUrl(vkVideo.src);
        var box = document.getElementById('captcha-download');
        if (box && !document.getElementById('goon-vk-hint')) {
          var hint = document.createElement('div');
          hint.id = 'goon-vk-hint';
          hint.textContent = 'Tap the box below to start the video';
          box.insertBefore(hint, box.firstChild);
        }
        if (box && !vkScrolled) {
          vkScrolled = true;
          try { box.scrollIntoView({ block: 'center' }); } catch (e) {}
        }
        // Nakladka "Loading video..." zaslania strone przez 15 sekund. Dla hostera, ktory
        // WYMAGA kliknięcia, to znaczy 15 sekund gapienia sie w spinner, a potem dopiero
        // szansa na interakcje. Gdy widget zabezpieczenia sie wyrenderuje, mowimy o tym
        // aplikacji, zeby zdjela nakladke od razu.
        var cap = document.getElementById('captcha');
        if (cap && cap.innerHTML !== '' && !window.__goonVkAsked && window.ReactNativeWebView) {
          window.__goonVkAsked = true;
          window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'needs_interaction' }));
        }
        // NIE rozciagamy tu niczego na pelny ekran. Pierwsza wersja robila to, gdy z
        // <video> znikala klasa hidden, ale strona ma data-setup, wiec video.js sam sie
        // inicjalizuje i rusza klasy ZANIM pojawi sie zrodlo. Efekt: czarny prostokat na
        // caly ekran nad pustym odtwarzaczem, czyli dokladnie czern, ktora user zglaszal,
        // i to szybciej niz wczesniej. Zostawiamy strone w spokoju: gdy pojawi sie adres
        // pliku, i tak przechodzimy na natywny odtwarzacz (scrape <source> albo podsluch
        // POST-a nizej), a jesli nie, user po prostu widzi normalna strone hostera.
      };
      document.addEventListener('DOMContentLoaded', vkReady);
      setInterval(vkReady, 600);

      // Bezposredni adres pliku DA sie przechwycic i nie trzeba do tego ogladac strony.
      // Po przejsciu zabezpieczenia strona robi POST na WLASNY adres z cialem
      // 'cf-turnstile-response=<token>' i dostaje JSON z polem link, czyli gotowy plik.
      // Sam token wymaga silnika JS (bez niego serwer oddaje HTML zamiast JSON-a,
      // sprawdzone), ale widget jest w trybie flexible z callbackiem, wiec na zwyklym
      // domowym laczu przechodzi sam, bez klikania. Podsluchujemy wiec ten jeden POST i
      // gdy tylko link sie pojawi, oddajemy go aplikacji, ktora przechodzi na natywny
      // odtwarzacz. Oswojony wyglad strony zostaje jako zabezpieczenie na wypadek, gdyby
      // zabezpieczenie jednak zazadalo kliniecia.
      //
      // Bierzemy tylko odpowiedz na POST do wlasnej domeny strony: skrypty reklam tez
      // robia zapytania i ich JSON-y bywaja podobne.
      var vkOpen = XMLHttpRequest.prototype.open;
      var vkSend = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function(method, reqUrl) {
        try {
          this.__goonVkOwn = String(method).toUpperCase() === 'POST' &&
            new URL(String(reqUrl), location.href).origin === location.origin;
        } catch (e) {
          this.__goonVkOwn = false;
        }
        return vkOpen.apply(this, arguments);
      };
      XMLHttpRequest.prototype.send = function() {
        var self = this;
        try {
          if (self.__goonVkOwn) {
            self.addEventListener('load', function() {
              try {
                var j = JSON.parse(self.responseText);
                if (j && typeof j.link === 'string') vkSendUrl(j.link);
              } catch (e) {}
            });
          }
        } catch (e) {}
        return vkSend.apply(this, arguments);
      };
    }
  } catch (e) {}
  // Na KAZDYM hosterze z brama Cloudflare KONCZYMY tutaj. Ponizej patchujemy prototypy
  // HTMLMediaElement, klikamy w plakat i usuwamy elementy uznane za reklamy, a Turnstile
  // potrafi uznac tak zmodyfikowane srodowisko za podejrzane i odrzucic weryfikacje
  // (zgloszenie: "wywolanie cloudflare dziala, ale weryfikacja jest negatywna").
  //
  // Rodzina dooda doszla 2026-08-26. Playmogo (tam laduje myvidplay i doply) renderuje
  // widget przez turnstile.render z size flexible, DOPIERO po kliknieciu w play,
  // i trzyma go w kontenerze o klasie captcha-player z z-index 100000, czyli w tym,
  // co nasz usuwacz nakladek traktuje jak reklame. Do tego nasze auto-klikniecie w plakat
  // odpalalo ta brame, zanim widget zdazyl sie wyrenderowac.
  //
  // Na stronie pliku i tak nie potrzebujemy ani wyciszania autoplay, ani ad-blocka,
  // a bezposredni link przechwytujemy podsluchem powyzej.
  if (goonTurnstileHost) return;

  // -- 0a. Mute autoplay until the FIRST user gesture (kills the unmuted-audio flash
  //        gdy WebView otwiera stronę żeby przechwycić stream, report dccc05e4).
  //        Sam override play() nie wystarczał: player hostera po starcie ustawiał
  //        \`video.muted = false\` / \`video.volume = 1\` i dźwięk wracał (raport usera
  //        2026-07-20: "łapie z głosem przed ExoPlayerem"). Więc LOCKUJEMY muted/volume
  //        na poziomie prototypu, każda próba odciszenia PRZED gestem jest ignorowana.
  //        Po tapie usera (watch-in-WebView dla CF-blocked hosterów) odblokowujemy i
  //        odciszamy. W ścieżce scrape→native gestu nie ma → WebView zostaje niemy do
  //        końca (i tak go nie słychać, gra ExoPlayer). Patch leci
  //        injectedJavaScriptBeforeContentLoaded, więc jest PRZED elementami page JS.
  try {
    var _goonOrigPlay = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function() {
      if (!window.__goonUserGestured) { try { this.muted = true; this.volume = 0; } catch (e) {} }
      return _goonOrigPlay.apply(this, arguments);
    };
    var _mDesc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'muted');
    if (_mDesc && _mDesc.get && _mDesc.set) {
      Object.defineProperty(HTMLMediaElement.prototype, 'muted', {
        configurable: true,
        get: function() { return _mDesc.get.call(this); },
        set: function(v) {
          if (!window.__goonUserGestured && v === false) { _mDesc.set.call(this, true); return; }
          _mDesc.set.call(this, v);
        },
      });
    }
    var _vDesc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'volume');
    if (_vDesc && _vDesc.get && _vDesc.set) {
      Object.defineProperty(HTMLMediaElement.prototype, 'volume', {
        configurable: true,
        get: function() { return _vDesc.get.call(this); },
        set: function(v) {
          if (!window.__goonUserGestured && v > 0) { _vDesc.set.call(this, 0); return; }
          _vDesc.set.call(this, v);
        },
      });
    }
    var _goonAllowSound = function() {
      if (window.__goonUserGestured) return;
      window.__goonUserGestured = true;
      // User tapnął → chce dźwięk: odcisz wszystko co już gra (watch-in-WebView).
      try {
        var els = document.querySelectorAll('video, audio');
        for (var i = 0; i < els.length; i++) { try { els[i].muted = false; els[i].volume = 1; } catch (e) {} }
      } catch (e) {}
    };
    window.addEventListener('touchstart', _goonAllowSound, { once: true, capture: true });
    window.addEventListener('click', _goonAllowSound, { once: true, capture: true });

    // Attribute-autoplay (<video autoplay>) NIE przechodzi przez override play() (wywołanie
    // wewnętrzne silnika) i element domyślnie jest UNMUTED → dźwięk buchał mimo locka
    // (raport usera 2026-07-22: "dalej stream nie jest wyciszony przed ExoPlayerem").
    // Proaktywnie ciszymy: na zdarzeniu 'play'/'loadeddata' (firują też dla attr-autoplay)
    // + krótki poll (scrape trwa ~sekundy). Property-lock wyżej trzyma je wyciszone między
    // tickami. Web Audio nie ruszamy, przeglądarka i tak gate'uje AudioContext do gestu.
    var _goonForceMute = function() {
      if (window.__goonUserGestured) return;
      try {
        var els = document.querySelectorAll('video, audio');
        for (var i = 0; i < els.length; i++) {
          try { els[i].muted = true; els[i].volume = 0; } catch (e) {}
        }
      } catch (e) {}
    };
    document.addEventListener('play', _goonForceMute, { capture: true });
    document.addEventListener('loadeddata', _goonForceMute, { capture: true });
    document.addEventListener('volumechange', _goonForceMute, { capture: true });
    var _goonMutePoll = setInterval(function() {
      if (window.__goonUserGestured) { clearInterval(_goonMutePoll); return; }
      _goonForceMute();
    }, 40);
    // Bezpiecznik: przestań pollować po 20s (scrape dawno skończony), nie zżeraj CPU.
    setTimeout(function() { try { clearInterval(_goonMutePoll); } catch (e) {} }, 20000);
  } catch (e) {}

  // -- 0. Anti-adblock detection bypass --------------------------------------
  // Hostery sprawdzają czy ad-script się załadował (np. /js/dnsads.js ustawia
  // \`window.cRAds\`). Blokujemy te requesty na poziomie AD_HOSTS, więc flag
  // pozostaje undefined → pełnoekranowy "Disable AdBlock" overlay zakrywa player.
  // Bug-report \`02444895\` 2026-05-20 (Luluvid czarny ekran): hostery
  // sprawdzają flag w \`$(function(){})\` które odpala się po ad-script load.
  // Pre-ustawiamy flagi PRZED kodem strony żeby anti-adblock przeszedł.
  // Lista jest defensywna, większość overlapuje (dnsads.js ustawia różne nazwy
  // zależnie od skinu hostera). Nie szkodzi mieć wszystkie ustawione.
  try {
    window.cRAds = 1;
    window.adsbygoogle = window.adsbygoogle || [];
    window.canRunAds = true;
    window.cantRunAds = false;
    window.isAdBlockActive = false;
  } catch (e) {}

  // -- 1. Ad-network domain blocklist ----------------------------------------
  // Sync z app/extractors/tubes/_embed_iframe.py:AD_DOMAIN_RE. Match na hostname
  // jakikolwiek URL którego host KOŃCZY się tym (uwzględnia subdomeny ib.hoirms.com).
  // Hostery aggregator tubes (porn4days, siska/playmogo) wstrzykują ad scripts +
  // popunder iframes z tych domen po CAPTCHA solve. Bez block widać pełnoekranowe
  // reklamy nakładane na player.
  const AD_HOSTS = [
    'hoirms.com','propellerads.com','popads.net','popcash.net','trafficstars.com',
    'exoclick.com','adsterra.com','happyleafmotion.com','adskeeper.com',
    'hilltopads.com','juicyads.com','trafficjunky.net','adblade.com',
    'mavrtracktor.com','adtng.com','bluetrafficstream.com','smartpop.io',
    'mypornclub.com','cdntrafficstars.com','trafficfactory.biz','popcrn.com',
    'popmyads.com','adcash.com','chaturbate.com','stripchat.com','streamate.com',
    'willingcease.com','doubleclick.net','googlesyndication.com',
    'google-analytics.com','googletagmanager.com',
    // Popunder networks często widywane na DoodStream-rebranding hostach
    'ib.hoirms.com','traffichaus.com','plugrush.com','clickadu.com',
    'redirectvoluum.com','clickaine.com','hilltopads.net','popshq.com',
    // VIDEO-ad CDN/VAST preroll (mp4), KVS hosty (yespornvip/pornditt) wstrzykują
    // preroll który scrape inaczej łapie zamiast contentu. 2026-06-01.
    'trafostatic.com','bkcdn.net','gripi.online','dipi.online','tsyndicate.com','sacdnssedge.com',
    'marzaent.com','yomeno.xyz','cdn-fc.com','tapioni.com','fh-wgt.com',
    'xlivrdr.com','dynspt.com','svtrck.site','urlhaus.com',
    // xtremestream (perverzija) trzyma preroll/midroll na własnym bunny-CDN i odtwarza je
    // ZANIM poda właściwy stream. Bez blokady user widział reklamę lecącą w kółko
    // ("zacina się na pierwszych sekundach i robi loop", bug-reports 40ec88cc / 92e9133e).
    // isLikelyAd odsiewał je już przy auto-extrakcji, ale sama strona i tak je ładowała.
    'opencdn.b-cdn.net',
    // Adcash: zapytanie o reklame niesie tytul strony w parametrze (cbtitle=<plik>.mp4),
    // a VIDEO_RE widzi ".mp4" takze w parametrach. Tak reklama trafiala do odtwarzacza
    // na vikingfile (2026-10-02).
    'adexchangerapid.com','usrpubtrk.com',
  ];
  const isAdHost = function(url) {
    if (!url) return false;
    try {
      let host = url;
      if (url.indexOf('//') !== -1) host = url.split('//')[1].split('/')[0];
      host = host.toLowerCase();
      for (let i = 0; i < AD_HOSTS.length; i++) {
        const ad = AD_HOSTS[i];
        if (host === ad || host.endsWith('.' + ad)) return true;
      }
    } catch (e) {}
    return false;
  };

  // window.open zwraca fake window (no-op) bo hostery nie wykrywają fail.
  window.open = function() {
    return { closed: false, focus: function() {}, close: function() {} };
  };

  // Block <a target="_blank"> i clicki na overlaye reklamowe.
  document.addEventListener('click', function(e) {
    let el = e.target;
    while (el && el.nodeType === 1) {
      if (el.tagName === 'A') {
        const href = el.getAttribute('href') || '';
        const target = el.getAttribute('target') || '';
        if (target === '_blank' || (href && href.startsWith('http') && !href.includes(location.host))) {
          e.preventDefault();
          e.stopPropagation();
          e.stopImmediatePropagation();
          return false;
        }
      }
      el = el.parentNode;
    }
  }, true);

  // Block dynamic ad-script injection. Hostery (DoodStream variant z siska) ładują
  // adsnet przez \`document.createElement('script').src = ad-url\` + appendChild. Patch
  // tych metod żeby filter URL przed insertem do DOM.
  const origCreateElement = Document.prototype.createElement;
  Document.prototype.createElement = function(tagName) {
    const el = origCreateElement.apply(this, arguments);
    if (typeof tagName === 'string' && /^(script|iframe|img)$/i.test(tagName)) {
      // Hook src setter, gdy URL jest ad-host, set noop URL żeby ad nie ładował się.
      let cachedSrc = '';
      try {
        Object.defineProperty(el, 'src', {
          configurable: true,
          get: function() { return cachedSrc; },
          set: function(v) {
            if (isAdHost(v)) { cachedSrc = ''; return; }
            cachedSrc = v;
            el.setAttribute('src', v);
          },
        });
      } catch (e) {}
    }
    return el;
  };

  // Patch appendChild + insertBefore żeby blokować już-ustawione ad src (przypadki
  // gdy ad-network ustawi src przed appendChild). Dla iframe + script + img.
  const filterAdNode = function(node) {
    if (!node || node.nodeType !== 1) return node;
    const tag = (node.tagName || '').toUpperCase();
    if (!/^(SCRIPT|IFRAME|IMG)$/.test(tag)) return node;
    const src = node.getAttribute && (node.getAttribute('src') || '');
    if (src && isAdHost(src)) {
      // Zwracamy zaślepkę zamiast prawdziwego node, appendChild zakończy się
      // sukcesem ale fizycznie nic do DOM nie idzie. Hostery nie wykrywają fail.
      return document.createComment('blocked-ad');
    }
    return node;
  };
  const origAppendChild = Node.prototype.appendChild;
  Node.prototype.appendChild = function(node) {
    return origAppendChild.call(this, filterAdNode(node));
  };
  const origInsertBefore = Node.prototype.insertBefore;
  Node.prototype.insertBefore = function(node, ref) {
    return origInsertBefore.call(this, filterAdNode(node), ref);
  };

  // Block location.href / location.assign cross-origin nav (popunder via redirect).
  try {
    const origAssign = Location.prototype.assign;
    Location.prototype.assign = function(url) {
      if (isAdHost(url)) return;
      return origAssign.apply(this, arguments);
    };
    const origReplace = Location.prototype.replace;
    Location.prototype.replace = function(url) {
      if (isAdHost(url)) return;
      return origReplace.apply(this, arguments);
    };
  } catch (e) {}

  // -- 1.5. Cookie/consent auto-dismiss --------------------------------------
  // Tube'y typu hqporner mają cookie-consent gate ("Allow All / Allow Essential
  // Only") który blokuje kt_player JS, player nie inicjalizuje się dopóki user
  // nie kliknie. INJECTED_JS scrape \`<source>.src\` odpala się więc za wcześnie
  // (DOM nie ma jeszcze video). Auto-klikamy consent żeby odblokować player.
  //
  // Bezpieczeństwo: klikamy TYLKO element którego tekst pasuje do consent-frazy
  // ORAZ leży w kontenerze z markerem cookie/consent/gdpr (≤6 przodków). To
  // wyklucza przypadkowy klik w reklamę "Continue to site".
  const CONSENT_TEXT_RE = /^(allow all|accept all|accept|accept & continue|accept and continue|i accept|i agree|agree|agree & continue|got it|enable all|consent|continue|ok|akceptuj.*|zgadzam.*|zgoda|rozumiem|wyra(z|ż)am zgod)$/i;
  const CONSENT_CTX_RE = /(cookie|consent|gdpr|privacy|cmp|onetrust|didomi|cookiebar|cookie-?notice)/i;
  const dismissConsent = function() {
    const els = document.querySelectorAll('button, a, [role="button"], div[onclick], span[onclick], input[type="button"], input[type="submit"]');
    for (let i = 0; i < els.length; i++) {
      const el = els[i];
      const txt = ((el.textContent || el.value || '') + '').trim();
      if (!txt || txt.length > 32) continue;
      if (!CONSENT_TEXT_RE.test(txt)) continue;
      // Kontekst: element lub ≤6 przodków ma cookie/consent marker (class/id).
      let ctx = el, depth = 0, inCtx = false;
      while (ctx && depth < 7) {
        const cn = ctx.className;
        const sig = ((typeof cn === 'string' ? cn : (cn && cn.baseVal) || '') + ' ' + (ctx.id || '')).toLowerCase();
        if (CONSENT_CTX_RE.test(sig)) { inCtx = true; break; }
        ctx = ctx.parentElement; depth++;
      }
      if (!inCtx) continue;
      try {
        el.click();
        window.ReactNativeWebView.postMessage(JSON.stringify({type: 'consent_dismissed'}));
      } catch (e) {}
    }
  };

  // Niektóre hostery wstrzykują full-screen <iframe> jako ad, usuwamy periodically.
  // Plus iframe-ad już istniejące przed naszym patchowaniem (race condition).
  const removeAdIframes = function() {
    document.querySelectorAll('iframe').forEach(function(f) {
      const src = f.src || '';
      if (isAdHost(src)) { f.remove(); return; }
      const isPlayer = /\\/(?:e|embed|player|hls)\\//.test(src);
      const isCurrentOrigin = src.includes(location.host);
      if (!isPlayer && !isCurrentOrigin && src.startsWith('http')) {
        f.remove();
      }
    });
    // AdBlock-detection overlays. Defense-in-depth dla bug-report \`02444895\`,
    // gdyby ktoś wszedł na hostera który NIE używa \`window.cRAds\` flag, usuwamy
    // div po id/klasie. Luluvid (#adbd.overdiv), streamwish/doodstream warianty.
    const ADBLOCK_OVERLAY_RE = /(^|\\s)(adbd|adblock|adb-detect|adblocker-detect|overdiv)(\\s|$)/i;
    document.querySelectorAll('#adbd, .overdiv, [class*="adblock"], [id*="adblock"]').forEach(function(d) {
      const sig = (d.id || '') + ' ' + (typeof d.className === 'string' ? d.className : '');
      if (ADBLOCK_OVERLAY_RE.test(sig)) d.remove();
    });
    // Również full-screen overlay divs (ads często overlay na video element)
    document.querySelectorAll('div[style*="z-index"], div[style*="position: fixed"], div[style*="position:fixed"]').forEach(function(d) {
      const style = d.getAttribute('style') || '';
      // Heurystyka: full-screen overlay div z high z-index + brak <video> w środku.
      if (/z-index:\\s*(\\d{4,}|2147)/.test(style) && !d.querySelector('video')) {
        const rect = d.getBoundingClientRect();
        if (rect.width > window.innerWidth * 0.7 && rect.height > window.innerHeight * 0.5) {
          d.remove();
        }
      }
    });
  };
  // -- 1.6. Play-poster auto-click -------------------------------------------
  // Bug-report 5e89ef7e (porndoe): "Trzeba wejść na porndoe, zaakceptować
  // cookies, dać Play i dopiero idzie wideo". Porndoe (i niektóre inne) NIE
  // ładują video.src do DOM dopóki user nie kliknie poster-overlay z play
  // arrow. Bez kliku player JS nie inicjalizuje, INJECTED_JS XHR sniffer się
  // nie odpala, user widzi statyczny obrazek + reklamy obok.
  //
  // Markery klasy/id "play poster": player-poster-play (porndoe), big-play-button
  // (videojs), vjs-big-play-button, jw-icon-display (jwplayer), btn-big-play,
  // mejs__overlay-button (mediaelement.js), play-button, btn-play.
  // Bezpieczeństwo: musi być wewnątrz kontenera z player marker (≤6 przodków).
  const PLAY_POSTER_RE = /(player-poster-play|player-poster-arrow|big-play-button|vjs-big-play-button|jw-icon-display|btn-big-play|mejs__overlay-button|play-button|btn-play|videoPlayButton)/i;
  const PLAYER_CTX_RE = /(player|video-js|vjs|jw-player|jwplayer|mejs|videoplayer)/i;
  const clickPlayPoster = function() {
    const els = document.querySelectorAll('button, a, div, span, [role="button"]');
    for (let i = 0; i < els.length; i++) {
      const el = els[i];
      const sig = ((typeof el.className === 'string' ? el.className : '') + ' ' + (el.id || ''));
      if (!PLAY_POSTER_RE.test(sig)) continue;
      // ≤6-deep container z player markerem.
      let ctx = el.parentElement, depth = 0, inPlayer = false;
      while (ctx && depth < 6) {
        const csig = ((typeof ctx.className === 'string' ? ctx.className : '') + ' ' + (ctx.id || '')).toLowerCase();
        if (PLAYER_CTX_RE.test(csig)) { inPlayer = true; break; }
        ctx = ctx.parentElement; depth++;
      }
      if (!inPlayer) continue;
      try {
        el.click();
        window.ReactNativeWebView.postMessage(JSON.stringify({type: 'play_poster_clicked'}));
      } catch (e) {}
    }
  };

  // Age-gate auto-accept: 4k69 ma modal "Are you 18 or above?" z przyciskiem
  // \`#pop_up_18_yes\`, który blokuje init jwplayera → INJECTED_JS nie wyłuska
  // streamu (report 5de3fbc5). Klik precyzyjnie po id, jednoznaczne, bezpieczne.
  const dismissAgeGate = function() {
    const btn = document.querySelector('#pop_up_18_yes, [id*="18_yes"], [id*="age_yes"], [id*="ageyes"]');
    if (btn) { try { btn.click(); } catch (e) {} }
  };

  setInterval(function() {
    removeAdIframes();
    dismissConsent();
    dismissAgeGate();
    clickPlayPoster();
  }, 1000);
  // Pierwsza próba consent/age-gate natychmiast (modal bywa w SSR HTML), bez czekania
  // na pierwszy tick interwału.
  dismissConsent();
  dismissAgeGate();

  // -- 2. Auto-extract m3u8/mp4 -----------------------------------------------
  const VIDEO_RE = /https?:\\/\\/[^"'\\s<>]+\\.(?:m3u8|mp4|mpd)(?:\\?[^"'\\s<>]*)?/i;
  // Intermediate / session-bound URL-e: KVS \`get_file/...\` to NIE jest grywalny
  // strumień, to redirect (302) zależny od cookies/sesji WebView. \`<video>.src\`
  // pokazuje właśnie ten intermediate, ale ExoPlayer robi osobny request (bez cookies
  // WebView) → CDN zwraca 410 (bug yespornvip 2026-05-31). Prawdziwy CDN URL (po 302)
  // NIE pojawia się w video.src ani XHR/fetch (native media loader go ładuje), ale JEST
  // w Performance resource timing, skanujemy je niżej. Skip get_file tutaj, żeby nie
  // wysłać niegrywalnego URL-a do ExoPlayera.
  const INTERMEDIATE_RE = /\\/get_file\\//i;
  // Scrubber preview / heatmap / sprite / storyboard mp4 (np. \`..._preview_v6_a-352x220.mp4\`)
  // NIE jest właściwym video. Wymiary NxN albo preview/heatmap markery.
  const PREVIEW_RE = /(preview|heatmap|sprite|storyboard|thumb|[?&/]\\d{2,3}x\\d{2,3}[/._])/i;
  const seen = new Set();
  function report(url) {
    if (!url || seen.has(url)) return;
    if (!VIDEO_RE.test(url)) return;
    if (INTERMEDIATE_RE.test(url)) return;  // KVS get_file, niegrywalny standalone
    if (PREVIEW_RE.test(url)) return;        // scrubber preview / heatmap clip
    if (isAdHost(url)) return;               // VAST preroll mp4 (trafostatic/bkcdn/...), NIE content
    seen.add(url);
    try {
      window.ReactNativeWebView.postMessage(JSON.stringify({type: 'video_url', url: url}));
    } catch (e) {}
  }

  const xhrOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method, url) {
    report(url);
    return xhrOpen.apply(this, arguments);
  };
  const origFetch = window.fetch;
  window.fetch = function(input, init) {
    const u = typeof input === 'string' ? input : (input && input.url) || '';
    report(u);
    return origFetch.apply(this, arguments);
  };

  // -- 3. Auto-tap + DOM scan -------------------------------------------------
  let ticks = 0;
  const interval = setInterval(function() {
    ticks++;
    document.querySelectorAll('video, source').forEach(function(el) {
      if (el.src) report(el.src);
      if (el.currentSrc) report(el.currentSrc);
      // Auto-play: niektóre playery wymagają jawnego play() po click. Jeśli paused
      // i ma valid src, próbujemy odpalić.
      if (el.tagName === 'VIDEO' && el.paused && (el.src || el.currentSrc)) {
        try {
          // Start muted (UX request 2026-06-07: dźwięk dopiero po geście usera).
          // Bonus: muted autoplay jest dozwolony przez politykę przeglądarki, więc
          // video faktycznie rusza bez gestu → szybsza ekstrakcja CDN URL (potem
          // nav.replace na NativeVideoPlayer). W odsłoniętym WebView dźwięk włącza
          // user przez własne kontrolki playera hostera.
          el.muted = true;
          const p = el.play();
          if (p && p.catch) p.catch(function(){});
        } catch (e) {}
      }
    });
    // Performance resource scan, łapie REALNY CDN media URL (po 302 z get_file), który
    // <video> faktycznie pobiera, a którego nie widać w video.src/XHR/fetch. Cross-origin
    // entries mają .name (URL) czytelne mimo braku Timing-Allow-Origin. To kluczowy fix
    // dla KVS (yespornvip/freshporno/...): ExoPlayer dostaje portable CDN URL zamiast
    // session-bound get_file → koniec 410.
    try {
      const res = performance.getEntriesByType('resource');
      for (let i = 0; i < res.length; i++) report(res[i].name);
    } catch (e) {}
    // Jeśli mamy video URL i video się odpaliło, możemy zatrzymać polling.
    // Próg podniesiony 5→15: po auto-dismiss cookie consent kt_player (hqporner)
    // potrzebuje kilku sekund na init, zbyt wczesny stop łapał tylko preroll-ad
    // URL zanim pojawił się prawdziwy <source>. 15 ticków = ~15s retry window.
    if (seen.size > 0 && ticks > 15) clearInterval(interval);
    if (ticks > 90) clearInterval(interval);
  }, 1000);

  true;
})();
`;
