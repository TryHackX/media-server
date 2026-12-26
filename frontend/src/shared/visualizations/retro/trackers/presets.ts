import type { ScenePreset } from "../types";

/**
 * The tracker screens' presets: each program's main screen playing along, its code a chunk of
 * its own. The names are the programs' own, so the list keeps them as they are. The list goes
 * by platform, each roughly in the order the programs came out.
 */
function tracker(id: string, name: string, load: ScenePreset["load"]): ScenePreset {
  return { id, name, translate: false, load };
}

export const TRACKER_PRESETS: readonly ScenePreset[] = [
  // Amiga
  tracker("tracker-ust", "Ultimate Soundtracker 1.21", () => import("./ultimatesoundtracker").then(({ createUltimateSoundtracker }) => createUltimateSoundtracker)),
  tracker("tracker-doc-soundtracker", "D.O.C SoundTracker 2.0", () => import("./docsoundtracker").then(({ createDocSoundTracker }) => createDocSoundTracker)),
  tracker("tracker-noisetracker", "NoiseTracker 2.0", () => import("./noisetracker").then(({ createNoiseTracker }) => createNoiseTracker)),
  tracker("tracker-futurecomposer", "Future Composer 1.4", () => import("./futurecomposer").then(({ createFutureComposer }) => createFutureComposer)),
  tracker("tracker-sidmon1", "SidMon 1.0", () => import("./sidmon1").then(({ createSidMon1 }) => createSidMon1)),
  tracker("tracker-sidmon", "SidMon II", () => import("./sidmon").then(({ createSidMon }) => createSidMon)),
  tracker("tracker-octamed", "OctaMED Professional 4.0", () => import("./octamed").then(({ createOctaMED }) => createOctaMED)),
  tracker("tracker-oktalyzer", "Oktalyzer 1.57", () => import("./oktalyzer").then(({ createOktalyzer }) => createOktalyzer)),
  tracker("tracker-protracker", "ProTracker 2.3", () => import("./protracker").then(({ createProTracker }) => () => createProTracker("scope"))),
  tracker("tracker-protracker-spectrum", "ProTracker 2.3 · Spectrum", () => import("./protracker").then(({ createProTracker }) => () => createProTracker("spectrum"))),
  tracker("tracker-ahx", "AHX 2.3d", () => import("./ahx").then(({ createAHX }) => createAHX)),
  // DOS and Windows
  tracker("tracker-composer669", "Composer 669 1.3", () => import("./composer669").then(({ createComposer669 }) => createComposer669)),
  tracker("tracker-screamtracker", "Scream Tracker 3.21", () => import("./screamtracker").then(({ createScreamTracker }) => createScreamTracker)),
  tracker("tracker-fasttracker", "Fasttracker II", () => import("./fasttracker").then(({ createFastTracker }) => createFastTracker)),
  tracker("tracker-impulsetracker", "Impulse Tracker 2.14", () => import("./impulsetracker").then(({ createImpulseTracker }) => createImpulseTracker)),
  tracker("tracker-modplug", "ModPlug Tracker 1.16", () => import("./modplug").then(({ createModPlug }) => createModPlug)),
  // Commodore 64 and Amstrad CPC
  tracker("tracker-soundmonitor", "SoundMonitor 1.1", () => import("./soundmonitor").then(({ createSoundMonitor }) => createSoundMonitor)),
  tracker("tracker-jch", "JCH Editor 3.04", () => import("./jch").then(({ createJch }) => createJch)),
  tracker("tracker-cpc-soundtracker", "Soundtracker DMA 2.0", () => import("./soundtrackerdma").then(({ createSoundtrackerDma }) => createSoundtrackerDma)),
  tracker("tracker-arkos", "Arkos Tracker 3", () => import("./arkostracker").then(({ createArkosTracker }) => createArkosTracker))
];
