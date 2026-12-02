/**
 * Changelog bundlowany z apką → ZAWSZE zgodny z tym, co przyszło OTA (te same zmiany
 * lecą w tym samym bundlu). WhatsNewModal pokazuje wpisy nowsze niż ostatnio widziany
 * (`lastSeenChangelogId` w SecureStore) i oznacza najnowszy jako przeczytany.
 *
 * Przy każdym publish OTA: DOPISZ nowy wpis NA GÓRZE (newest-first), z nowym `id`.
 * Treść user-facing (bez wewnętrznego żargonu), to widzi użytkownik. Trzymamy ok. 15
 * ostatnich wpisów; starsze są w historii gita.
 */

export type ChangelogEntry = {
  /** Stabilny, rosnący identyfikator (np. data + seq). Newest-first w CHANGELOG. */
  id: string;
  /** Krótki, ludzki tytuł daty/wersji pokazywany w nagłówku wpisu. */
  date: string;
  /** Punkty zmian, krótkie, user-facing. */
  items: string[];
};

export const CHANGELOG: ChangelogEntry[] = [
  {
    id: '2026-12-01a',
    date: 'December 2026',
    items: [
      'SupJAV: when the first server has lost the video or your network blocks it, the app moves on to the next server by itself.',
      'Watch later: videos you only started watching stay on the list. Only ones watched to the end drop off.',
    ],
  },
  {
    id: '2026-11-30b',
    date: 'November 2026',
    items: [
      'Watch later: tap the clock on a scene or movie, or press and hold a tile and pick Watch later. Open the list from More > Watch later. Anything you watch to the end drops off by itself.',
    ],
  },
  {
    id: '2026-11-30a',
    date: 'November 2026',
    items: ['Comics: animated comics no longer crash the app after a few pages. Only the pages on screen play.'],
  },
  {
    id: '2026-11-29a',
    date: 'November 2026',
    items: [
      'Pick which tabs show in the bottom bar: Settings > Bottom tabs. Scenes always stays.',
      'Comics: new comics and fresh chapters now show up at the top of Latest right away instead of days later.',
    ],
  },
  {
    id: '2026-11-27a',
    date: 'November 2026',
    items: [
      'Movie ratings are gone from posters and movie pages: most movies had no real rating and showed 0.0.',
    ],
  },
  {
    id: '2026-11-26a',
    date: 'November 2026',
    items: [
      'New Comics tab: thousands of porn comics with genres, parodies, characters and artists, search and sorting.',
      'The reader scrolls through pages one under another and moves on to the next chapter by itself. It remembers where you stopped, and the Comics tab shows what you are reading under Continue reading.',
      'Comics can be starred and found in Favorites.',
    ],
  },
  {
    id: '2026-11-23a',
    date: 'November 2026',
    items: [
      'Thousands of full movies that tube sites posted as single videos now appear under Movies, with their cast, studio and cover. The play button shows the site name.',
    ],
  },
  {
    id: '2026-11-22e',
    date: 'November 2026',
    items: [
      'Performers can be filtered by cup size (A-B, C-D, DD-F, G+) and natural or enhanced. The size also shows next to each name. Sizes come from ThePornDB and StashDB, so lesser known performers may not have one yet.',
    ],
  },
  {
    id: '2026-11-22d',
    date: 'November 2026',
    items: [
      'eporner starts several seconds sooner on networks that block its video servers: like sxyprn, the app remembers that and goes straight to the working route.',
    ],
  },
  {
    id: '2026-11-22c',
    date: 'November 2026',
    items: [
      'A video that has not started after 30 seconds no longer spins forever: the app moves on to the next way of playing it, and tells you if none works.',
      'Playback reports now also cover videos that never started, so broken sources get noticed and fixed sooner.',
    ],
  },
  {
    id: '2026-11-22b',
    date: 'November 2026',
    items: [
      'sxyprn starts about 3 seconds sooner on networks where its direct link does not play: the app remembers that and goes straight to the working route.',
    ],
  },
  {
    id: '2026-11-22a',
    date: 'November 2026',
    items: [
      'galaxyporn plays again after its host moved to a new address. The page opens a few seconds sooner and shows which box to tap.',
      'Bug reports include a short note about thumbnails, so empty tiles are easier to track down.',
    ],
  },
  {
    id: '2026-11-20b',
    date: 'November 2026',
    items: [
      'Switching tabs keeps your place: Scenes stays where you scrolled and searches stay typed in.',
      'Hide gay, bi and trans scenes now also hides such movies.',
    ],
  },
  {
    id: '2026-11-20a',
    date: 'November 2026',
    items: [
      'Movies: posters have a Play button that starts the fastest link right away.',
      'latestpornvideo plays in the app again instead of hanging on "loading video".',
      'Merging scenes no longer reloads the lists behind it, and merged scenes keep a working thumbnail.',
    ],
  },
  {
    id: '2026-11-18a',
    date: 'November 2026',
    items: [
      'Settings > Hidden content: one switch hides gay, bi and trans scenes, including new tags and scenes that only say it in the title.',
    ],
  },
  {
    id: '2026-11-16b',
    date: 'November 2026',
    items: [
      'Links on a scene or movie are now ordered by how fast and reliably they start on your phone. The more you watch, the better the order fits your connection.',
    ],
  },
  {
    id: '2026-11-16a',
    date: 'November 2026',
    items: [
      'Favorites: performers in "Watched a lot" now have an X, so you can hide a suggestion without following.',
      'Player: when a host serves a broken file instead of the video, you now see "Video removed" instead of a page full of ads.',
      'JAV tab loads faster, and "Release date" no longer starts with scenes that are not out yet.',
    ],
  },
  {
    id: '2026-11-13a',
    date: 'November 2026',
    items: [
      'Scenes: when your filters leave the list empty, it now says so and has a "Reset filters" button. With several tags, a scene needs all of them.',
      'Movies: covers missing on some new movies (mostly German DVDs) are back.',
    ],
  },
  {
    id: '2026-11-12b',
    date: 'November 2026',
    items: [
      'Edge: the heart on a clip you liked earlier now removes the like instead of liking it again.',
      'Performer page: "Reset all filters" keeps the release date order.',
    ],
  },
  {
    id: '2026-11-12a',
    date: 'November 2026',
    items: [
      'New site: xtapes scenes, often on the day of release. They play in the app player without ads and come first in the Watch list.',
      'hqporner, pornoflix, rule34video and a few other sites no longer get stuck on "Resolving…" when the site stops answering.',
      'rule34video: clips from 1 minute show up again (before, only those over 3 minutes).',
    ],
  },
  {
    id: '2026-11-10a',
    date: 'November 2026',
    items: [
      'Studio, performer and tag names on the scene page stay readable on bright thumbnails: the blurred background now darkens right below the picture.',
      'Short clips and 8-minute trailers no longer show up next to full scenes.',
      'Titles with broken characters (mostly from eporner) are fixed, and duplicate movies are merged.',
    ],
  },
  {
    id: '2026-11-09b',
    date: 'November 2026',
    items: [
      'xtapes movies on 65s, 38x, 88z and 74k now play in the app player instead of the site player with ads.',
    ],
  },
  {
    id: '2026-11-09a',
    date: 'November 2026',
    items: [
      'Performer and tag chips on the scene page are easier to read on bright thumbnails.',
      'The scene page shows the same thumbnail as the list, and the quality badge no longer covers the date.',
      'Fewer wrong performers on scenes found by name search (short names like "Sara V" no longer match every "Sarah").',
    ],
  },
  {
    id: '2026-11-07a',
    date: 'November 2026',
    items: [
      'The Movies tab hides single scenes under 40 minutes that movie sites post next to full movies. Tap "Show" above the list to see them, and search still finds everything.',
    ],
  },
  {
    id: '2026-11-06a',
    date: 'November 2026',
    items: [
      'Edge has a filter: tap the funnel at the top, pick or search tags, and the feed shows only clips with them. Tap the x on the tag pill to go back to the full feed.',
      'fullporner plays again after the site changed its player.',
    ],
  },
  {
    id: '2026-11-05a',
    date: 'November 2026',
    items: [
      'Performer and studio pages hide clips under 10 minutes, mostly studio promos. Tap "Show" above the list to see them.',
      'Copies of the same scene with the same thumbnail or a short promo cut of it are merged into one scene.',
      'Genres like "Deep Throat" or "Step Mom" no longer show up as performers, and xhamster titles lose the ID at the end.',
    ],
  },
  {
    id: '2026-11-04a',
    date: 'November 2026',
    items: [
      'Mixdrop videos on pandamovies, mangoporn and xmoviesforyou load directly on your phone, which is faster and easier on our server.',
      'xmoviesforyou scenes that only have a Dood link now play instead of showing an error.',
      'A short promo clip no longer plays instead of the video on some mypornerleak scenes.',
    ],
  },
  {
    id: '2026-11-03b',
    date: 'November 2026',
    items: [
      'mypornerleak and pornbusy videos hosted on morencius play in the app player instead of a web page with ads.',
      'Porntrex no longer shows the same scene twice, and fewer genres or studios show up as performers on pornxp scenes.',
      'Movies listed as "Vol. 4" and "4" on different sites are one movie now.',
    ],
  },
  {
    id: '2026-11-03a',
    date: 'November 2026',
    items: [
      'When a video found through a web player fails in the app player, you land back on the web player instead of "Playback failed".',
      'After the player recovers a broken link, it keeps using the working one (also for Copy link, Cast and quality changes).',
      'Chromecast shows one error instead of repeating it, and is not offered for links the TV cannot open.',
      'The Tags A-Z list loads all tags, Favorites loads faster, and watched counts work for every performer.',
      'More hqporner and pornoflix videos play in the app player, and HD is picked over SD.',
      'A slow tap on the current tab scrolls back to the top again.',
    ],
  },
  {
    id: '2026-11-02p',
    date: 'November 2026',
    items: [
      'Video buffer is back to Standard by default: on a weak connection the bigger buffer made videos stutter. More and Max are still in Settings → Playback.',
      'A PIN longer than 4 digits can be typed on the lock screen again (it used to check after 4 digits and clear the field).',
      'Log out on the lock screen now starts fresh: your history and favourites are not shown without the PIN. Your sync code still brings them back.',
      'Pages opened after a playback error, and pop-ups in the private browser, stay inside the app instead of going to Chrome.',
      'Creator clips in Edge are protected from screenshots and screen recording, like the main player.',
      '"Resolving..." no longer spins forever after a network switch: requests now give up and offer a retry.',
    ],
  },
  {
    id: '2026-11-02o',
    date: 'November 2026',
    items: [
      'Videos start faster again: the bigger video buffer from this morning made the player wait for 25 seconds of video before the first frame. It now kicks in once playback starts, and jumping ahead resumes sooner.',
      'watchporn, freshporno, neporn and yesporn scenes open straight in the player (with the quality picker) instead of a slower web view first.',
    ],
  },
  {
    id: '2026-11-02n',
    date: 'November 2026',
    items: [
      'hqporner videos now load straight from their server to your phone instead of going through ours.',
    ],
  },
  {
    id: '2026-11-02m',
    date: 'November 2026',
    items: [
      'Thousands of scenes removed from hqporner play again: they now come from pornoflix.com, which mirrors the same videos.',
    ],
  },
  {
    id: '2026-11-02l',
    date: 'November 2026',
    items: [
      'New option in Settings → Playback: Tap a scene to play it. Tapping a tile then starts the scene right away and Back returns to the list; the ⓘ button on the tile opens its details.',
    ],
  },
  {
    id: '2026-11-02k',
    date: 'November 2026',
    items: [
      'Tags → A-Z is grouped by letter, with the alphabet down the right edge: tap a letter or slide your finger along it to jump. It lists tags with at least 50 scenes (5 in JAV and Anime); search finds the rest.',
    ],
  },
  {
    id: '2026-11-02j',
    date: 'November 2026',
    items: [
      'Player: the new Similar button opens a row of similar scenes over the video, which keeps playing. Tap one to switch to it.',
    ],
  },
  {
    id: '2026-11-02i',
    date: 'November 2026',
    items: ['Movie pages get a blurred copy of the poster as their background, like scene pages.'],
  },
  {
    id: '2026-11-02h',
    date: 'November 2026',
    items: [
      'Favorites → Movies gets the same summary as scenes: how many you saved and have not watched yet, a Surprise me button that opens a random one, and a Not watched yet row of posters.',
    ],
  },
  {
    id: '2026-11-02g',
    date: 'November 2026',
    items: [
      'Favorites → Performers suggests performers you watch a lot but have not followed yet, with a Follow button. Followed performers show how many of their scenes you watched.',
      'Performer pages say how many of their scenes you watched.',
    ],
  },
  {
    id: '2026-11-02f',
    date: 'November 2026',
    items: [
      'Favorites → Scenes starts with a summary: how many you saved, how many you have not watched yet and from how many sites. Surprise me plays a random favorite, one you have not watched yet when there is one.',
      'A Not watched yet row shows the favorites you saved but never played.',
    ],
  },
  {
    id: '2026-11-02e',
    date: 'November 2026',
    items: [
      'Scene pages have a blurred copy of the thumbnail as their background, and the thumbnail sits in a rounded frame on top of it.',
    ],
  },
  {
    id: '2026-11-02d',
    date: 'November 2026',
    items: [
      'The bottom bar marks the open tab with a highlight that slides over to the tab you pick. You can also press and hold the bar and slide your finger across it, the tab under your finger opens when you let go.',
    ],
  },
  {
    id: '2026-11-02c',
    date: 'November 2026',
    items: [
      'The slide tour at first start is gone. Instead, short tips point at the real buttons the first time you open Scenes, Sites, Edge and the player. Settings → Show tips again brings them back.',
    ],
  },
  {
    id: '2026-11-02b',
    date: 'November 2026',
    items: [
      'New Tile layout with a live preview: pick 1, 2 or 3 per row, square or round corners, the title below the picture, on it or hidden, and which badges show (length, quality, site, play button). Find it under More on the Scenes tab or in Settings → Grid.',
    ],
  },
  {
    id: '2026-11-02a',
    date: 'November 2026',
    items: [
      'The player now loads more of the video ahead, so skipping forward plays at once and weak connections pause less. Change it in Settings → Playback → Video buffer (Standard, More, Max).',
      'The progress bar shows how much is already loaded, in a lighter color ahead of the playing position.',
    ],
  },
  {
    id: '2026-11-01a',
    date: 'November 2026',
    items: [
      'Edge and creator pages: when clips stay black or thumbnails stay empty because your network or region blocks RedGifs, the app now says so and suggests another network or a VPN, instead of showing nothing.',
    ],
  },
  {
    id: '2026-10-31a',
    date: 'October 2026',
    items: [
      'Player: swipe up or down on the right side of the video to change the volume.',
      'Player: new buttons at the bottom. The lock ignores touches until you unlock it, Fit / Zoom / Stretch changes how the picture fills the screen, and Next jumps to a similar scene.',
      'When a scene ends, a similar one starts after a short countdown. Cancel it on the card, or turn it off in Settings → Playback, where you can also set how far a double tap skips.',
      'Dragging the progress bar shows the time above your finger, and the player controls no longer hide while you are tapping them.',
      'Windows and sheets slide and fade in more smoothly, sheets close when you drag them down, and screens slide in from the side.',
    ],
  },
  {
    id: '2026-10-30b',
    date: 'October 2026',
    items: [
      'Version 0.4.5 is out as a new APK (the app will offer to install it). Android 7: the app no longer closes every time you leave a video or the Edge tab. Before, it crashed each time since version 0.4.3.',
    ],
  },
  {
    id: '2026-10-30a',
    date: 'October 2026',
    items: [
      'Edge: the auto swipe button has a new step, "end". It moves to the next clip when the current one finishes, instead of after a fixed 5 or 10 seconds.',
      'Site pages show all videos from the site, also the ones without a cast or date. Before, most fpo videos were missing from its page and from search there.',
    ],
  },
  {
    id: '2026-10-28a',
    date: 'October 2026',
    items: [
      'Android TV and Fire TV: the app stays in landscape after you close a video. Before, it turned the whole screen to portrait.',
      'Edge: a clip carries on playing when you come back to the app. Before, it stayed frozen on one frame until the next swipe. Thanks to a contributor for this fix.',
    ],
  },
  {
    id: '2026-10-26b',
    date: 'October 2026',
    items: [
      'JAV and Anime: the minimum length filter works now. Before, these sections ignored it and showed short clips anyway.',
      'JAV and Anime show a mix of sites at the top instead of mostly one or two of them.',
      'Performers no longer show "(as Name)" when it is the same name.',
      'sxyprn scenes get the whole cast the site lists, not only one performer.',
      'mypornerleak posts without a video are marked as removed instead of playing an ad.',
      'Refresh thumbnail works for perverzija scenes again.',
      'paradisehill movies are hidden while their video server is down; they come back when it is fixed.',
    ],
  },
  {
    id: '2026-10-26a',
    date: 'October 2026',
    items: [
      'Movies now start the same way as scenes: your default quality is picked automatically, other qualities can be chosen, and a link the site removed is marked so you do not see it again.',
      'Long-press on a movie link opens it in the private in-app browser, like scene links.',
    ],
  },
  {
    id: '2026-10-25c',
    date: 'October 2026',
    items: [
      'More cleanup under the hood. Nothing should look different; if something stopped working, report it with the ? button.',
    ],
  },
  {
    id: '2026-10-25b',
    date: 'October 2026',
    items: [
      'Performer, studio and tag pages now load more scenes as you scroll. Before, they stopped at 200, so for many performers most of their scenes were missing.',
      'The scene count on those pages grows as more scenes load, instead of stopping at the first page.',
      'Opening a scene no longer sends the same tag request twice.',
    ],
  },
  {
    id: '2026-10-25a',
    date: 'October 2026',
    items: [
      'When your internet provider or country blocks a site, the player now says so and suggests a VPN or another source, instead of a raw error. The Mark broken button is hidden there, because the video itself is fine.',
    ],
  },
  {
    id: '2026-10-24a',
    date: 'October 2026',
    items: [
      'Fixed a rare crash right after leaving Edge for another tab.',
      'Movie posters now load through our server, so they show up on networks that block the poster site. Before, most of the Movies tab could stay blank there.',
    ],
  },
  {
    id: '2026-10-23c',
    date: 'October 2026',
    items: [
      'Under the hood cleanup: a lot of old code is gone, everything should work as before. If something stopped working for you, report it with the ? button.',
      'pornxp: when a video stops loading, the app now fetches a fresh link by itself, like it already did for other sites.',
      'Movie chapters longer than an hour show hours too (1:15:00 instead of 75:00).',
    ],
  },
  {
    id: '2026-10-23b',
    date: 'October 2026',
    items: [
      'Clips you open from a creator profile now use the same sound setting as Edge, and muting one mutes the other. Before, they always started muted.',
      'Edge: moving to the next clip no longer blinks black or jumps from the cover picture to the video. The cover stays until the video is playing, then the video fades in.',
      'Edge: coming back from a creator page carries on with the clip from where it stopped, not from the start.',
    ],
  },
  {
    id: '2026-10-23a',
    date: 'October 2026',
    items: [
      'Edge uses much less memory. On some phones the app closed after opening a clip from a creator page; that should no longer happen.',
      'Edge pauses while a creator page is open, so the clip underneath no longer keeps playing and auto swipe waits until you are back.',
    ],
  },
  {
    id: '2026-10-22a',
    date: 'October 2026',
    items: [
      'Edge: you can now hide AI-generated clips. Tap the tag icon at the top and switch on "Hide AI-generated clips". It works on clips their creators tagged as AI.',
      'Edge: the same sheet has a new Hide tab, so any tag can be hidden for good and brought back later.',
    ],
  },
  {
    id: '2026-10-21a',
    date: 'October 2026',
    items: [
      'Updates no longer restart the app a few seconds after you open it. A new version downloads quietly and is ready the next time you start the app.',
      'With an app PIN set, the lock screen shows right away instead of waiting on "Checking for updates".',
    ],
  },
  {
    id: '2026-10-20a',
    date: 'October 2026',
    items: [
      'perverzija and supjav scenes start more reliably: when the site blocks our server, the app loads the page itself.',
    ],
  },
  {
    id: '2026-10-19a',
    date: 'October 2026',
    items: [
      'More room to type in the Scenes search box: Performers, Tags and Favorites moved behind a new More button next to Filters.',
      'Pop-ups and bottom sheets no longer run off the screen on small phones, in landscape or with large text, and their buttons stay above the gesture bar.',
      'The bug report box stays in view when the keyboard opens.',
      'Edge: the tag picker is now called Boost tags, shows the tags your feed already leans toward and has a Reset boosts button.',
    ],
  },
  {
    id: '2026-10-18a',
    date: 'October 2026',
    items: [
      'Site pages: search and tags share one row with the back button, plus an eye button that hides the site from your feed. Hidden sites stay in Sites, dimmed, and their pages still work.',
      'Similar scenes: long-press one that is the same as the scene you are viewing to merge it in.',
      '"Mark as invalid" on the only working link of a scene now says why it was kept and offers to hide the scene.',
      'playmate links in movies play in the app, new movie posters load again, supjav links fail less often.',
    ],
  },
  {
    id: '2026-10-16b',
    date: 'October 2026',
    items: [
      'Movies of a favorite performer added since your last visit are marked NEW and listed first.',
      'Merge duplicate movies like scenes: long-press the one to keep, tap its copies, then Merge.',
      'Movies numbered differently ("8" and "VIII") or from the same studio spelled differently are now merged automatically.',
    ],
  },
  {
    id: '2026-10-16a',
    date: 'October 2026',
    items: [
      'xtapes movies fall back to a second stream when the first one fails or is blocked on your network.',
      'TV: setting a PIN works with the remote. An OK key now sits in the keypad, the Next button was below the edge of the screen.',
    ],
  },
  {
    id: '2026-10-15e',
    date: 'October 2026',
    items: [
      'New movie source: xtapes, with 3 to 5 fresh full movies a day, often on the day they come out. They play in the app player.',
    ],
  },
  {
    id: '2026-10-15d',
    date: 'October 2026',
    items: [
      'After merging duplicate scenes, the scene page shows all merged sources right away instead of the old list.',
      'Marking the only source of a scene as broken no longer hides the whole scene when the video still exists on the site; 366 scenes hidden this way are back.',
      'Site lists filtered by a tag load much faster (fullmovies with a tag: from up to 15 s to under half a second).',
    ],
  },
  {
    id: '2026-10-15c',
    date: 'October 2026',
    items: [
      'rule34video starts playing more than twice as fast: the app reads the video straight from the page instead of loading it twice.',
    ],
  },
  {
    id: '2026-10-15b',
    date: 'October 2026',
    items: [
      'Version 0.4.4 is out as a new APK (the app will offer to install it). Fire TV and Android TV: the item selected with the remote now has a clear outline, so you can see where you are. Tablets start straight in landscape instead of a narrow strip.',
    ],
  },
  {
    id: '2026-10-15a',
    date: 'October 2026',
    items: [
      'hentaimama plays again, and xanimeporn plays in the app instead of downloading the file.',
      'porndish played one of the same two videos for every scene because of a cache bug on their side. Each scene now plays its own video.',
      'perverzija works again after their site started blocking us this morning.',
      'Movies from mangoporn show their DoodStream and Mixdrop links again, and titles like "Watch ... Porn Movie Online Free" are cleaned up.',
      'Deleted fpoxxx and sxyland videos no longer play an ad or a random clip instead of the scene.',
    ],
  },
  {
    id: '2026-10-13b',
    date: 'October 2026',
    items: [
      'Version 0.4.3 is out as a new APK (the app will offer to install it). Android TV: the app no longer crashes when it was opened from two places at once, for example the TV home screen and a shortcut. Crash reports from the native side now carry enough detail to be fixed.',
    ],
  },
];

export const NEWEST_CHANGELOG_ID = CHANGELOG.length ? CHANGELOG[0].id : null;

/** Wpisy nowsze niż `lastSeenId`. Pierwsze uruchomienie albo marker spoza listy (np. wpis
 *  przycięty z historii) → tylko najnowszy; lastSeen == najnowszy → pusto. */
export function unseenEntries(lastSeenId: string | null): ChangelogEntry[] {
  if (!CHANGELOG.length) return [];
  const idx = lastSeenId ? CHANGELOG.findIndex((e) => e.id === lastSeenId) : -1;
  if (idx === -1) return [CHANGELOG[0]];
  return CHANGELOG.slice(0, idx);
}
