# The page (frontend)

For somebody who changes the code. TypeScript and Vite, without a framework. Every page has an HTML entry of its own, and once it is open `router.ts` moves
between them without loading anew, so the music plays on.

Other documents: visualizers in `VISUALIZERS.md`, presets, textures and icons of your own in `VENDOR.md`.

## Routes

| Address | What it is |
|---|---|
| `/` | the start page |
| `/login/` | signing in, signing up, links from e-mails (`?activate=`, `?email_change=`) |
| `/music/`, `/movies/` | libraries; `?collection=` opens a playlist, `?play=` one item |
| `/collections/` | playlists, your own and shared ones |
| `/account/` | my account; `/account/name/` is somebody's public profile |
| `/admin/` | the panel: overview, accounts, security, groups, library, genres, subtitles, indexing, statistics, activity |
| `/guest/` | the page of a guest link |
| `/media-next-api` | the PHP bridge: session, catalogue, tickets |
| `/media-transfer/` | files from the Python service |

The page can stand in a subfolder: `MEDIA_APP_BASE=/media-next/ npm run build`, and the same path in Apache and in `[app] base_url`
(`PUBLIC-EXPOSURE.md`).

## Structure

```text
frontend/
  index.html, login/ music/ movies/ collections/ account/ admin/ guest/   HTML entries
  public/theme-boot.js   the theme before the first frame
  public/sw.js           working without a network
  scripts/               the build, conversion of presets, tools for tests
  src/router.ts          moving between pages
  src/pages/             pages; library/, account/ and admin/ are parts of them
  src/shared/            what more than one page uses
  src/shared/player/     the music player: bar, queue, visualizer panel
  src/shared/viewer/     the film window
  src/shared/visualizations/
  src/styles/            styles
```

**Rules of security.** Elements are made with `createElement` and `textContent`, without `innerHTML`, styles in attributes, foreign fonts or a CDN. The page's
policy is `script-src 'self' 'wasm-unsafe-eval'`. The only exception is the sign-in page, which loads the script of the chosen challenge provider, so it has a
policy of its own in Apache.

## Building and testing

Node 20.19 (of line 20), or 22.12 and newer.

```bash
cd frontend
npm ci
npm run build
npm test
```

- A new page is made in `public/assets/build.next` and takes the place of `public/assets/build` only when it is ready. A failed build leaves the working page
  alone.
- `npm run types`, which a build begins with, checks the types: the whole page strictly, and the AVS engine and VoltViz's sound by the looser
  `tsconfig.json` of their folders.
- `npm test` runs every `src/**/*.test.ts` and `scripts/**/*.test.mjs` file (from Node 22.18). One file:
  `node --import ./scripts/test-hooks.mjs --test src/shared/qr.test.ts`.
- `scripts/test-hooks.mjs` loads any module of the page in a test and puts in empty styles and images. `stub()` replaces a module, and
  `scripts/test-fakes.mjs` gives an imagined page, graphics card and clock.
- Install scripts of other people's packages do not run (`frontend/.npmrc`). `hlslparser-js` brings in the withdrawn `core-js` 2: it has no successor, and
  works only during the build.

## Styles

- **Two entries.** Every page loads `styles/core.css`: colours, basics, windows, signing in. The application loads `styles/app.css`, with one file for each part of
  the screen. `admin-panel.css` comes with the code of the panel.
- **The order is part of the styles.** Everything in `app.css` lies in the layer `pages`, where the later of two equal rules wins. Write a correction into the
  rule in the file of its part of the screen, and not into a separate file at the end.
- **Colours only in `tokens.css`.** Other files take a variable, or build transparency from its version in numbers: `rgb(var(--color-accent-rgb) / 12%)`. Change
  both versions of a colour together. The exception is `visualizations/voltviz/stage.css`, where the name of a class is a colour.
- **Width thresholds.** New rules use 34, 48 and 64 rem. Older ones stand where the content of an element stops fitting, so moving them changes the layout on real
  devices. The dock asks about its own width (`@container dock`, 68 and 92 rem); `shared/player/contracts.ts` reads the same numbers, so change them together.
- **Touch:** targets of 44 px and fields of 16 px under `@media (pointer: coarse)`. The insets of a phone's screen are `--safe-top` and the other three.
- **The width of the page** is limited only by what is on it: paragraphs in `ch`, grids with `auto-fill` and the smallest card.

### Theme and motion

- A theme is a `[data-theme="…"]` block in `tokens.css`. It belongs to the account, and the copy in `localStorage["media-theme"]` is there only so that
  `theme-boot.js` can set it before the first frame. The background colours of both themes are in three places (`tokens.css`, `theme.ts`, `theme-boot.js`), and
  `theme.test.ts` keeps them the same.
- Only `opacity`, `transform` and `clip-path` are animated, and everything goes off with the system's “reduce motion” setting. Times and curves are in
  `tokens.css`, the same numbers for scripts in `shared/motion-math.ts`.
- `shared/motion.ts`: `startTransition()` for a change of page, `flipFrom()` for an element that changes its place, `dismiss()` for closing with a way out.
  `arrive()` in `shared/dom.ts` animates cards only the first time they are shown.

## Shared building blocks (`src/shared/`)

| File | What for |
|---|---|
| `api.ts` | the only way to the bridge: `request()`, repeating after a challenge, a password and a new token; `failureText()` gives the server's reason |
| `dom.ts`, `fields.ts` | making elements; form fields (`setShown()` also switches a hidden field off) |
| `confirm.ts`, `dialog.ts`, `modal.ts`, `toast.ts` | questions, windows and messages instead of `window.confirm` and `alert` |
| `password-dialogs.ts` | the window “The session has ended”, and the password once more before an important change |
| `places.ts` | history: `goTo()`, `renamePlace()`, `openLayer()` |
| `rating.ts`, `section-tabs.ts`, `action-menu.ts`, `list-picker.ts`, `tooltips.ts` | stars, tabs, the “⋯” menu, long lists, tooltips |
| `collection-card.ts`, `collection-picker.ts`, `smart-rules.ts` | the card of a playlist, “Add to a collection”, the rules of a smart list |
| `format.ts`, `datetime.ts` | every time and size shown to a person |
| `outbox.ts` | what waits for the network to be saved |
| `spatial-nav.ts` | the arrows of a remote |
| `random-id.ts` | `randomId()`, because `crypto.randomUUID` does not work over plain HTTP |
| `media-session.ts` | title, cover and buttons on a locked screen and headphones |
| `captcha.ts`, `step-up.ts`, `pow.ts` | challenges; the built-in one is counted in the background |
| `qr.ts`, `two-factor-ui.ts` | the QR code of two-step verification, drawn here |
| `icons.ts` | the list of icons; their codes are in `styles/icons.css`, and `icons.test.ts` keeps them in step |

### Texts

The Polish text is the key: `t("Zapisz")`. The English words are in `shared/i18n-en/`, one file for each part of the page: `app.ts`, `server.ts` (the
sentences of the PHP bridge), `genres.ts`, `admin.ts`, `visualizers.ts`. The first three come with every page, the others with their code (`needWords()`).
`i18n-texts.test.ts` says when a text has no translation or stands in the wrong file.

## Behaviour worth knowing

- **The end of a session.** Reading ends at the sign-in page, which comes back to the same place. Saving shows a window for the password and repeats itself after
  signing in, once at most. Saving in the background (a place in a film, the queue) shows a message only once.
- **The answer `428`** is handled in one place, `request()`: the challenge, the pass, the repeat. In the application it is always the built-in challenge, because the
  page's policy lets no foreign scripts in.
- **History.** A page, a folder and a playlist are separate entries with their scrolling remembered. The address changes only through `goTo()` and
  `renamePlace()`; a `pushState` called directly loses that place.
- **“Back” closes what is on top.** On a phone every window, sheet and menu is a layer with an entry of its own in the history.
- **Unsaved changes.** Escape, “Back”, the background and a pull down ask first (`closeOrAsk()`); the X and “Cancel” do not.
- **A page that is no longer on the screen finishes nothing.** After every `await` of its own `mount()` checks whether it is still on top. The film window
  (`videoRevision`) and subtitles (`revision`) do the same.
- **A new version of the program.** When a piece of code did not come, the router asks for `manifest.json`: an answer means a new version and the page opens anew,
  silence means no network. Nothing loads anew by itself while music or a film plays.
- **Without a network** `sw.js` returns a copy of the page when it has all of its files too. It answers only for the addresses of this application.
- **Plays and ratings wait for the network** (`outbox.ts`): up to 200 entries, for a month at most, separately for each account. The server gets their age and not
  their time, and takes back nothing newer.
- **A television** (known by its browser, or by the lack of a mouse and touch) is walked with arrows: `spatial-nav.ts` looks for the nearest thing by its position,
  and a card is one stop. Whoever uses an arrow for something else answers first; the place an arrow leads to can be named (`data-nav-down`). On a computer the arrows
  scroll until the keyboard stands on a card. It needs a browser from Chromium 107 on: an older one does not know `@layer` and shows no styles.
- **A card that stays on the list does not leave the document** (`place()` in `grid-window.ts`), because it would lose the focus.
- **Dictionaries, the queue and the account's settings** send only the piece that changed, so a tab left open for a week does not take back changes from another
  device.

## The library and the start page

`pages/library-page.ts` joins the parts in `pages/library/`: `listing.ts` (what is on the list), `toolbar.ts`, `filters.ts`, `places.ts` (the address),
`selection-bar.ts` (what is done to the ticked items; the server says what it really changed, and “Undo” takes back exactly that), `sources.ts` (queues), `cards.ts`,
`previews.ts` (pictures), `grid-window.ts`, `cover-dialog.ts`, `transfers.ts`. There are 240 cards on the page at most. The list grows page by page from a place, and not
from a page number.

`pages/home.ts` draws the shelves of `?action=home`. `shared/home-model.ts` says which ones, in what order and under what title. A new shelf is one entry in the table
`SHELVES`.

`pages/admin/panel.ts` is downloaded after the rights are checked. Every tab is made once, and new data change it in place; a tab with unsaved changes keeps its
fields. A successful save and a refresh of the list are two separate things.

## The music player

- `shared/audio-player.ts` keeps the sound, the queue, the history and the saved state, but draws nothing. `dock.ts`, `queue-panel.ts` and `visualizer-panel.ts` in
  `shared/player/` draw, through the interfaces in `contracts.ts`.
- A folder, results and a playlist are always played with `playSource()` (`queue-loaders.ts`): the track starts at once, and the list follows it. Of two quick starts
  the last one wins.
- The state has two keys in `localStorage`: `media-player-state-v1:<account>` (the queue) and `media-player-progress-v1:<account>` (the track and the second, every
  2.5 s). When it is brought back, the newer one wins.
- Of several tabs of one browser one plays and saves the state (`player-tabs.ts`).
- Shuffling goes after the track that plays, and switching it off plays on from that track's place on the list.
- **The reserve** (`music-reserve.ts`) is how many minutes of a track are loaded ahead: the account's choice, and one minute when the browser
  says that the network is mobile or that data are to be saved. The service keeps to it (`ARCHITECTURE.md`), so it does not depend on the
  browser, and the player tells the service what it cannot know: that it paused, where it jumped, and that the music stands although it should
  play. How much is loaded comes from `buffered`; a browser that leaves it empty tells how far it jumped.
- **A lost connection** (`stream-watch.ts`): twice a second the player compares the track's clock with the last look. When the clock stands and nothing more
  has been loaded for 6 seconds (30 for a track that has not opened yet, twice as long after every try that brought nothing), it asks for a new
  ticket and goes on from the same second. Errors and `waiting` are not enough: Firefox sends neither when a connection dies in silence. An old
  stream that comes back in the meantime plays on (`revived()`). The requests the player waits for have a time limit, because a dead connection
  would hold them for minutes.
- **Quick jumps** count as two, the first and the last (`jumpTo()`), and the bar waits 0.2 s for the finger that drags it. Firefox goes through
  every jump it was asked for, about 5 MB each in a mix of three hours.
- **The next track** (`bringNext()`): there are two audio elements. When the track that plays is loaded to its end and has a minute left, the other
  element gets the beginning of the next one, as long as it is known which that is (`upNext()`). At the end they change places, and nothing is
  fetched again. A pause stops the loading where it is, a change of what follows empties the element, and a jump back leaves it alone. A
  phone that lets only the first element sound gets the track there.
- The visualizers' `AudioContext` is resumed at every start and when the tab comes back to the front, because a phone suspends it after a call and the music would
  “play” in silence.
- The volume slider goes away where a page cannot set it (iPhone).
- Loudness is the slider times the fading of the sleep timer times the levelling (`applyVolume()`). Levelling only turns down, by the track's `gain`
  (`CATALOG-WORKER.md`).
- The sleep timer (`sleep-timer.ts`) remembers an hour, and the player looks at it at every `timeupdate`, because a phone with a dark screen holds ordinary timers up.
- The queues of other devices come from open sessions; after signing out they are gone.

## The film window

- `shared/media-viewer.ts` keeps the window and the stream, and its parts are in `shared/viewer/`: `controls.ts`, `subtitles.ts`, `tracks.ts`, `up-next.ts` and others.
  Both modes, the browser's player and compatibility mode, offer the same actions (`film-keys.ts`).
- **Compatibility mode** sends one long answer from FFmpeg. `stream-buffer.ts` feeds it to the browser and keeps the reserve from the settings
  (`video_buffer_seconds`, 60 s). Seeking inside the reserve does not start a new stream.
- **A broken stream is not the end of a film** (`stream-recovery.ts`): the next one is asked for when 5 s are left. Three in a row that break in the same place stop the
  film with a reason and a button.
- **A film whose connection died without a word** is noticed the same way as a track (`stream-watch.ts`): a file played as it is gets a new address
  (`renewed-source.ts`, also on the page of a shared link), a stream in compatibility mode is asked for anew. With the page's own buffer the reader
  itself notices, after 15 seconds without a byte while there is room for more, and the next stream comes before the loaded part ends
  (`stream-buffer.ts`). Chrome gives a stream without a length the length of what it has, so the end of what is loaded is never taken for the end of the film.
- **The cursor** (`resting-cursor.ts`) goes away 2.8 seconds after the last move over a film, as the controls do in full screen. Only a real move of a
  mouse counts: keys and changes of the page under a cursor that stands do not bring it back.
- **The original file** gets a new address when the old one runs out (`renewed-source.ts`). A browser passes over a picture in an unknown codec without an error, so the
  page checks `videoWidth` and moves to compatibility mode.
- **The place in a film** (`saved-place.ts`) is saved every 20 s, at a pause and when the page disappears.
- **Sound and subtitles stay with the folder.** The account remembers the words a person chose them by (the language, a voice-over), and not the number of the track;
  `track-choice.ts` finds the one that fits before the stream starts.
- **The third episode in a row without a press** does not count down to the next one, but asks whether anybody is still watching (`up-next.ts`).

## The session and files

The session's cookie belongs to PHP and does not go into `localStorage`. The form token is in the tab's memory. A file begins with asking for a ticket for the number of
an item: the page never sends a path. A ZIP goes as a POST form, so that the long ticket does not get into the address. A group's download limit in the set window ends
with the answer `429` and a reason. `ARCHITECTURE.md` describes the rest.
