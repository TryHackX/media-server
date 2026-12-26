# Visualizers

For somebody who changes the code or adds a visualizer. Code: `frontend/src/shared/visualizations/`. Where to get presets of your own and where
to put them: `VENDOR.md`. Licences: `NOTICE.md`.

| Name in the panel | What it is | Where |
|---|---|---|
| Internal | 16 of the project's own 2D visualizers and 40 WebGL 2 presets (“Fable”) | `internal.ts`, `fable/` |
| Favourites | favourite presets of all the others | `favorites-visualizer.ts` |
| MilkDrop, Geiss (MilkDrop) | MilkDrop presets on the butterchurn engine | `milkdrop.ts` |
| Geiss (Winamp) | the Geiss 4.30 plug-in, ported from its code | `geiss/` |
| AVS (Winamp) | a fork of webvs with its own compiler of equations | `avs/` |
| VoltViz | the visualizers of the voltviz project | `voltviz/` |
| Sound Forms | 36 of the project's own 3D presets | `soundforms/` |
| Retro Classics | Atari Video Music, tracker screens, VSG+, Cthugha | `retro/` |
| Shaders | Monkey Hi Hat and music_visualizer, only with a pack of your own | `shaders/` |

## How a plug-in works

Every visualizer is a plug-in from a `…-plugin.ts` file, entered in the registry (`registry.ts`). All of them arrive in one module, `kit.ts`,
when the panel is first opened (`loadVisualizers()` in `player/visualizer-panel.ts`). Those with presets share the interface
`ExternalVisualizer` (`types.ts`) and the same building blocks, so they behave alike:

| File | What it does |
|---|---|
| `choice.ts` | what should be on the screen: a pinned preset or the one Auto deals. The visualizer asks `due()` every frame and says how it went: `shown`, `fail`, `miss` or `gone` |
| `failed-presets.ts` | presets that failed in this browser, and those too heavy for the device |
| `quality.ts`, `adaptive.ts` | how large a picture may be: the panel's quality button, and the size that follows the frame time |
| `stage.ts` | a stage with a cross-fade |
| `engine.ts` | mounts one visualizer, remembers the ‹ › history and comes back after the graphics card was lost |
| `fetching.ts`, `storage.ts` | downloads with a time limit, and the browser's storage |
| `preset-search.ts`, `preset-catalogs.ts` | one search over the lists of all plug-ins |

### What a visitor sees

- **Auto** is a deck of cards: every preset once before any comes back. “Favourites only” works from two favourites on the list.
- **A preset too heavy for the device** (under about 22 frames a second for some ten seconds) stays on the list, but Auto goes on from it and passes it
  over for a month. When six in a row are slow, the device is to blame and none of them is remembered. “Full” quality switches this off.
- **‹ and ›** walk through the history of presets shown. At its end › draws the next one in Auto, or takes the next on the list, and with the dice
  switched on a random one. A double click on the picture does what › does.
- **A preset that failed** leaves the list, Auto and the search until the next version of the page, for 30 days at most. “Bring back the skipped
  ones” at the end of the list returns them at once. When the browser may be to blame, only the second failure counts.
- **A preset that cannot be downloaded** stays on the list, and Auto passes it over for a minute.
- **Losing the graphics card** is not the preset's fault: the engine comes back after 1, 5 and 20 s, and then asks with a button.
- **A closed panel and a tab in the background** draw nothing.

### Sound

- Visualizers are tuned for 44.1 and 48 kHz. Faster sound is read like 48 kHz: `rateFactor()` in `audio-rate.ts` gives 2 or 4, the window grows by
  as much, and samples are averaged. Whoever reads sound directly does the same.
- `stereoTap()` gives the left and right channel. A mono recording goes to both; the browser's own splitter would leave the right one empty.
- `decimate()` turns samples that are not numbers into silence; otherwise they stay in the averages for ever.
- Volume and mute come after the analyser, so the picture sees the music as it is.
- **Analysers are lent** (`analysers.ts`): `takeAnalyser()` instead of `createAnalyser()`, and at the end `giveAnalyser()`. Chrome never frees a
  node that was connected once.
- `options.track()` gives the title and the artist, and `trackCover()` the cover: an address, `null` (there is none) or `undefined` (still
  loading).

### Pace and size

- Presets that move the picture by a fixed step per frame get 60 frames a second on average on every screen (`frame-limit.ts`, field `perFrame`).
  The rest count movement from time (`dt`).
- A pace that depends on loudness has to be added up: `phase += dt * pace`. Multiplying the time since the start by the pace gives jumps and
  flicker after a few minutes.
- `pixelRatio()` in `adaptive.ts` says how dense a picture should be: as dense as the screen, but two pixels per point at most, and in all no more
  than a 1440p screen has. `AdaptiveScale` makes it smaller on weaker hardware and takes back a step that did not help. Where a change of size
  wipes out trails, give a few fixed sizes (`steps`).

### Flashes and calm mode

More than three flashes a second can cause a seizure in somebody with photosensitive epilepsy, and many MilkDrop and AVS presets go beyond that.
So the panel asks at its first opening, and the leaf on the bar switches calm mode on (`calm.ts`). Without a choice it follows the system's
“reduce motion” setting. The picture then changes slowly (`calm-picture.ts`), and Auto passes over presets with the `flashing` field. “Fable” and
Sound Forms have a calm mode of their own, without trails (`calmsItself`).

To measure: `tests/test_browser_visualizers.py --browser`, before a release that touches visualizers. Add presets of your own with the variable
`MEDIA_SERVER_TEST_FLASHES`.

### A new visualizer or preset

1. A file `name-plugin.ts` with an entry in the registry; load the code with `import()`, and let the list of presets download nothing.
2. Names in Polish through `t()`, the English ones in `shared/i18n-en/visualizers.ts`.
3. The identifier of a preset is for ever: favourites and saved choices stand on it.
4. `destroy()` frees everything the visualizer made on the graphics card and disconnects the analyser.
5. No `eval`, no styles in attributes and no foreign addresses: the page's policy does not allow them.
6. Add a test on the imagined card and clock (`frontend/scripts/test-fakes.mjs`), like those in the `*-player.test.ts` files.

## Internal and “Fable”

Internal draws on an ordinary 2D canvas. The “Fable” presets (ten visualizers with four presets each) share a WebGL 2 context made by
`fable/host.ts`. The list is in `fable/catalog.ts` and downloads no visualizer. Without WebGL 2 with a floating-point buffer these presets are not
on the list. Programs with several outputs are taken apart into separate ones, because Windows compiles them a second time at the first drawing and
the picture stops. Presets with the `usesSource` field work on the cover, an image or a film of your own.

Programs are shared by all presets, so the values of the last one stay in them: give all of them at every drawing (`fable-programs.test.ts` watches
over it). Firefox compiles shaders while the page stands still. There a visualizer with the `heavy` field does not come up in Auto, and one chosen by
hand first shows “Preparing the picture…”.

## MilkDrop and Geiss (MilkDrop)

The engine is one exact version of butterchurn, with patches applied while building (`scripts/butterchurn-patches.mjs`). A patch whose text no
longer fits stops the build and gives its name. The equations of presets are compiled to WebAssembly, hence `'wasm-unsafe-eval'` in the page's
policy.

The build converts presets from your own packs: `milkdrop-eel.mjs` reads equations the way MilkDrop does, and `milkdrop-hlsl.mjs` the shaders. A
preset that cannot be converted goes to `failed.txt` and does not stop the build (`MEDIA_BUILD_STRICT=1` makes it stop). Double presets, `.milk2`
of MilkDrop 3, are two presets held in the middle of a transition. Textures are downloaded only when a preset asks for them, and a preset waits for
them for 2.5 s at most.

## Geiss (Winamp)

Ryan Geiss's code in C++ and assembly, function by function, in `geiss/sim.ts`, without imports, so the tests run it directly. Three colour
depths: 32 bits (the usual), 16, and 8 with a palette. Maps and their names are in `geiss/maps.ts`. A visitor's own presets and messages stay in the
browser, in slots 00 to 99, as in the GEISS.INI file. A saved choice has the old identifier `geiss-classic`, which must not be changed.

## AVS (Winamp)

The engine is a fork of webvs (`avs/webvs/`). What differs most:

- `avs/eel.ts` counts the equations, and a faster way (`avs/eel-wasm-backend.ts`) makes WebAssembly of them. Both have to give the same numbers to
  the bit; the closures stay as the model and the reserve.
- It counts like AVS 2.81 and not like the newer EEL2: `%`, `&` and `|` on rounded values, true from 0.00001, eight characters in a variable's name,
  `sin` and `cos` as in the coprocessor.
- **A field set in `init()` is only declared.** The base constructor calls `init()` before the initialisers of fields, so a value beside the field
  would wipe out what `init()` set. `avs-effects.test.ts`, which runs every effect, watches over it.
- Effects webvs did not have are ported from the published sources of AVS. Ports of plug-ins without sources may live only in
  `frontend/vendor/avs-apes/`.
- Every build has the 24 presets of the pack “Starter” (`avs/starter.json`), made for this project, and the 17 of mscopes. `scripts/avs-presets.mjs` converts `.avs` files of your own packs; their identifier is “Name, pack and
  folders”, so moving a file loses its favourites.
- `webvs/avsWindow.ts` says how many pixels a line, a dot, an image and a text have: on a large screen they grow as if the window had 480 lines.
- The code of a preset has a limit of work per frame (`WORK` in `avs/eel.ts`), so no loop hangs the page.
- Programs and the second texture of an effect list are shared (`takeProgram`, `takeSpare`). An effect that switches the texture has to paint the whole
  frame or copy the one before (`copyOver`).
- The switches in `avs/debug.ts` are for the tests and for a page that compares with Winamp, which is not in the repository. The built page does not
  read them.

## VoltViz

The code of the voltviz project as close to the original as possible; changes are marked in the files with the word “Fork:”. Four visualizers
written for WebGPU have a second version in WebGL 2 (`visualizers/lib/webgl2.ts`, `visualizers/impl/gl/`) for browsers without WebGPU and for plain
HTTP. “Your Logo” appears with a logo of your own, and six visualizers under other licences with `voltviz-extra/`.

No scene draws more than a 1440p screen has (`lib/canvas2d.ts`). `lights.ts` gives the glow, and not `shadowBlur`, which blurs every object apart
in every frame; what stands still is drawn once. Shaders are compiled before a scene starts (`compiled()` in `lib/three.ts`).
`voltviz-cost.test.ts` measures what scenes cost. `svg-logo.ts` reads an SVG logo and `logo.ts` traces an image; both give the same shapes.

## Sound Forms

The project's own code in plain WebGL 2, without libraries. `catalog.ts` has the list, `pipeline.ts` finishes the picture, and `audio.ts` keeps the
history of the music in a texture the shaders read. The presets do not flash, so calm mode only slows time down.

## Retro Classics

Every scene draws in the resolution of the original, and `presenter.ts` enlarges it sharply to the panel. It does not show the same picture twice, so a
scene may hand it over in every frame. Atari Video Music is a simulation of the
circuit from patent US 4,081,829. The trackers are drawn anew. Without a pack of your own, Cthugha98 and Cthugha-4-Winamp are the project's own
versions, and ports from `frontend/vendor/cthugha/` take their place. Titles go through `retro/spelling.ts`, because the old typefaces have no Polish
or other special letters.

## Shaders

They are there only when the pack `frontend/vendor/shader-visualizers/` lies there during the build. The build turns GLSL into the browser's version
(`scripts/shader-visualizers.mjs`), and `shaders/` follows the rules of Monkey Hi Hat: several passes, effects and transitions. What cannot be
converted goes to `failed.txt`.
