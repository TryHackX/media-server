# Licence and attribution

This project is distributed under the **MIT** licence (`LICENSE`; copyright holder: TryHackX). The parts below are other
people's, and keep their own licences.

In the sources the text of a licence lies beside the code it belongs to. A release and every build have them together in
`public/assets/build/licenses/`, with those of the npm packages in `npm.md`.

## Code and data of others in this repository

| What | Where | From | Licence | Text |
|---|---|---|---|---|
| AVS engine and its bitmaps | `frontend/src/shared/visualizations/avs/webvs/`, `avs/webvs-resources/` | [webvs](https://github.com/azeem/webvs) 3.0.0, Azeem Arshad | MIT | `LICENSE-webvs.txt` |
| AVS effects ported from C++ | the files there whose heading names vis_avs | Nullsoft's vis_avs and [grandchild/vis_avs](https://github.com/grandchild/vis_avs) | BSD-3-Clause, © 2005 Nullsoft, Inc. | `LICENSE-vis_avs.txt` |
| AVS modern effects, simulations and 17 presets | `avs/webvs/mscopes/` | [mscopes](https://github.com/GarAlex/mscopes), Alexander Garmash | BSD-3-Clause | `LICENSE-mscopes.txt` |
| AVS preset converter | `frontend/scripts/webvsc/` | [@visbot/webvsc](https://github.com/visbot/webvsc) 2.3.0 | MIT | `LICENSE-webvsc.txt` |
| Geiss (Winamp) | `frontend/src/shared/visualizations/geiss/` | [Geiss 4.30](https://www.geisswerks.com/geiss/), Ryan Geiss | BSD-3-Clause | `LICENSE-geiss.txt` |
| MilkDrop's rules in the patched butterchurn | `frontend/scripts/butterchurn-patches.mjs` | MilkDrop 2, © 2005–2013 Nullsoft, Inc.; [BeatDrop](https://github.com/OfficialIncubo/BeatDrop-Music-Visualizer), © 2018 Maxim Volskiy | BSD-3-Clause | `LICENSE-milkdrop2-beatdrop.txt` |
| VoltViz visualizations and audio analysis | `frontend/src/shared/visualizations/voltviz/`, its stand-in cover `voltviz/images/` | [voltviz](https://github.com/sanderdw/voltviz) 0.35.1, VoltViz Contributors | MIT | `LICENSE-voltviz.txt` |
| Halftone Pulse's shapes, the icons, the map of the Netherlands | in VoltViz | sabosugi; [Lucide](https://lucide.dev) and Feather; © CBS, Kadaster | MIT; ISC and MIT; CC BY 4.0 | `NOTICE-voltviz.txt` |
| Noise and hash functions in shaders | `fable/core/glsl.ts`, `fable/core/post.ts`, `avs/webvs/avsSupport.ts`, `avs/webvs/mscopes/`, VoltViz's Laser Show | David Hoskins, Inigo Quilez, Nikita Miropolskiy | MIT | `LICENSE-noise.txt` |

What VoltViz had and this repository leaves out: Moss Ball and Flame (their shaders are CC BY-NC 4.0 and CC BY-NC-SA 3.0),
and Aurora Waves, Glow Sphere, Particles Stream and Inside Quantum (adaptations whose authors gave no licence or are not
known).

## Written here, after others

No code was copied for these; what was followed is named, so that nobody takes it for this project's idea.

| What | Followed |
|---|---|
| Transfer of files: ranges, ZIP64 (`src/media_server/`) | [TryHackX-Files](https://github.com/TryHackX/TryHackX-Files) by the same owner (PolyForm Noncommercial 1.0.0); a part copied from it word for word would need its notice |
| Equations of AVS and MilkDrop presets (`avs/ns-eel-syntax.ts`, `avs/eel2-parser.ts`, `frontend/scripts/milkdrop-eel.mjs`) | the grammar of ns-eel and EEL2, Cockos and Nullsoft (zlib licence) |
| What AVS heard (`avs/winamp-visdata.ts`) | the arithmetic of Winamp 5's published source (Winamp Collaborative License) |
| MilkDrop 3's double presets and sprites | the formulas described by [MDropDX12](https://github.com/shanevbg/MDropDX12) and the behaviour of MilkDrop 3.37 |
| Sound Forms | the look of some visualizations of vizz.fm |
| Retro Classics: Atari Video Music | US patent 4,081,829 (Robert J. Brown, Atari, 1978) and the C240's schematic and manual |
| Retro Classics: tracker screens | screenshots of the programs. Two of their fonts repeat other people's shapes nearly pixel for pixel: the IBM PC's text mode and the Commodore 64's characters |
| Retro Classics: Cthugha98, Cthugha-4-Winamp, VSG+ | descriptions, recordings and screenshots of Kevin "Zaph" Burfitt's, Krunoslav Pisačić's, Neven Pintaric's and fomalhaut's programs |

## Libraries

They are installed with the project and are not part of the repository.

- **In the browser**, on MIT, ISC or Apache-2.0: butterchurn and butterchurn-presets (each preset by the author its name
  gives), eel-wasm, three.js, d3-geo with d3-array and internmap, lucide, lodash-es, eventemitter3 and cropperjs. Font
  Awesome Free: CC BY 4.0 (icons), SIL OFL 1.1 (fonts) and MIT (code). The build itself uses tools on MIT, Apache-2.0,
  BSD-3-Clause, ISC, 0BSD and MPL-2.0 (lightningcss).
- **On the server**, from PyPI, on MIT, MIT-0, BSD, Apache-2.0 or PSF-2.0, with one exception: **mutagen**, which reads the
  tags of music, is **GPL-2.0-or-later**. No release contains it; the installer fetches it. The code of this project stays
  on MIT, but a product made of the two together has to follow the GPL.

## An owner's own packs

The 24 AVS presets every build has as the pack “Starter” (`avs/starter.json`) were made for this project and are under its MIT
licence. Everything in `frontend/vendor/` is something else.

`frontend/vendor/` is never in this repository nor in a release: presets, textures, shaders, ports and Font Awesome Pro an
owner may put there, on that owner's responsibility and for that owner's site. The list of what belongs where, with sources
and licences, goes with the packs.

## Names

Winamp, MilkDrop, Geiss, 3Dfx, Atari, Video Music, Commodore 64, Windows, Disney, Defqon.1, Razor 1911 and the names of the
trackers and of the other programs above belong to their owners. They say what a visualization recalls; nobody of them made
or endorsed it.
