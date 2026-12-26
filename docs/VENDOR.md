# Presets, textures and icons of your own

Things that may not be published go into `frontend/vendor/` **before** the page is built. The folder is outside git. What lies in it goes
into the page; what is not there, the page simply does not show.

> Never put these files into a public repository or a release package. Most presets have no licence, some are for non-commercial use only, and
> Font Awesome Pro may be used on your own server alone.

| Folder in `frontend/vendor/` | What goes there |
|---|---|
| `fontawesome-pro/` | the *Web* package of Font Awesome Pro 7, unchanged |
| `milkdrop-presets/<pack>/` | MilkDrop presets, `.milk` and `.milk2` |
| `milkdrop-textures/<pack>/` | images the presets ask for |
| `avs-presets/<pack>/` | Winamp presets, `.avs`, and their pictures |
| `avs-apes/`, `avs-videos/` | ports of AVS plug-ins and clips for the AVI effect |
| `shader-visualizers/volts-laboratory/` | shaders of Monkey Hi Hat |
| `shader-visualizers/music_visualizer/` | shaders of music_visualizer |
| `voltviz-logos/` | your logo for “Your Logo” (SVG or an image) |
| `voltviz-extra/` | six voltviz visualizers under other licences |
| `cthugha/` | ports of the Cthugha programs |

After adding files build the page (`npm run build` in `frontend/`), or start the installer from a clone and choose “Update”. The installer
says which packs it found. A build with large packs needs about 2 GB on the disk and 2 GB of memory for a while. The next one is shorter,
because converted presets stay in `frontend/.cache/`.

Only somebody signed in gets the presets, textures and ports: Apache watches over it (the `TRYHACKX_PACKS_KEY` block in the files of
`deploy/apache`). Icons are needed on the sign-in page, so everybody gets them. Deleting `runtime/sessions/packs-key` takes access away from
everybody with an old cookie, and those who are signed in get a new one by themselves.

## MilkDrop

Every folder in `milkdrop-presets/` is a pack of its own, named after the folder. Its first level of subfolders are categories. Just drop the
files in:

```text
frontend/vendor/milkdrop-presets/mine/Favourites/name.milk
```

Ready packs of projectM:

```bash
cd frontend/vendor
git clone --depth 1 https://github.com/projectM-visualizer/presets-cream-of-the-crop milkdrop-presets/cream-of-the-crop
git clone --depth 1 https://github.com/projectM-visualizer/presets-milkdrop-original milkdrop-presets/milkdrop-original
git clone --depth 1 https://github.com/projectM-visualizer/presets-projectm-classic milkdrop-presets/projectm-classic
git clone --depth 1 https://github.com/projectM-visualizer/presets-en-d milkdrop-presets/en-d
git clone --depth 1 https://github.com/projectM-visualizer/presets-milkdrop-texture-pack milkdrop-textures/projectm
```

The panel then has a **Preset pack** list. A pack with `beatdrop`, `milkdrop3` or `md3` in its name counts waves the way those programs do.

**Textures.** A preset asks for an image by the name of its file: `sampler_worms` is `worms.jpg`. JPEG, PNG, GIF, WebP and BMP are read; the
build names `.tga` and `.dds` as skipped. A file `SOURCE.txt` in a folder of textures, with the line `random-pool: no`, keeps them out of the
random draw. Images that were missing are listed in `frontend/.cache/milkdrop-presets/textures-missing.txt`.

## AVS

Every folder in `avs-presets/` is a pack, its subfolders are categories, and deeper ones are groups. Bitmaps beside the presets are found by
name, whatever the case of the letters.

## Shaders, VoltViz, Cthugha

- `shader-visualizers/`: the contents of the repositories [volts-laboratory](https://github.com/MV10/volts-laboratory) (`shaders`, `fx`,
  `crossfades`, `libraries`, `textures`) and [music_visualizer](https://github.com/bradleybauer/music_visualizer) (`src/shaders`). Only with
  them does the panel have “Shaders”.
- `voltviz-logos/`: each file is one preset, “Your Logo”.
- `voltviz-extra/`: the files `MossBall.ts`, `Flame.ts`, `AuroraWaves.ts`, `GlowSphere.ts`, `ParticlesStream.ts` and `InsideQuantum.ts` of
  [voltviz](https://github.com/sanderdw/voltviz). The first two have non-commercial licences and are signed with their authors' names.
- `cthugha/`: ports for Retro Classics; without them the project's own versions are there.

## Font Awesome Pro

On its own the page draws icons from the free Font Awesome 7. With a Pro licence the administrator can choose a style (Light, Thin, Duotone,
Sharp and others):

1. Download the **Web** package of version 7 from your Font Awesome account and unpack it into `frontend/vendor/fontawesome-pro/`, so that
   `css/`, `webfonts/`, `metadata/` and `manifest.json` lie there.
2. Build the page. The log says, for example, `Font Awesome Pro 7.3.1: 16 styles on offer`.
3. In the panel open **Library → Icons**, choose “Font Awesome Pro” and a style. Others see it the next time they open the page.

The list has only styles with every icon of the page, so that no empty square appears anywhere. After a build without the package the free icons
come back.

## When something is missing

The build names the files it could not convert at its end, and the whole list is in `failed.txt` in the cache folder
(`frontend/.cache/<kind>/`). The page is made all the same. To make every such file stop the build, set `MEDIA_BUILD_STRICT=1`.
