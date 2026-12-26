// Vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
import type { PulseMode, TrackerTuning } from './beatTracker';

/**
 * Music styles: what the engine may assume about the music. A style sets the tempo range and
 * prior (which metrical level is "the beat" when the onsets are ambiguous, e.g. 70 vs 140 BPM)
 * and when beat effects follow the half-time pulse instead of every tracked beat.
 *
 * Fork: only `auto`, since the player has no choice of a style. It makes no genre assumption: it
 * keeps the dance-music prior and decides the half-time pulse from the audio (see PulseSelector in
 * beatTracker.ts).
 */
export type StyleId = 'auto';

export interface StyleProfile {
  id: StyleId;
  /** Settings label. */
  label: string;
  /** One-line description for Settings. */
  description: string;
  tempo: {
    minBpm: number;
    maxBpm: number;
    /** Centre of the log-Gaussian tempo prior. */
    priorBpm: number;
    /** Width of the prior in octaves. */
    priorOctaves: number;
  };
  /**
   * When beat effects follow the half-time pulse (every other tracked beat) instead of every
   * tracked beat, for tracked tempi above `maxBpm` (see PulseMode in beatTracker.ts).
   */
  pulse: { mode: PulseMode; maxBpm: number };
  /** What beat effects fall back to when no beat is confident: kick onsets, or any accent (kick or snare). */
  fallback: 'kick' | 'accent';
  /** Beat tracker overrides, only where the genre evaluation showed they help. */
  tracker?: Partial<TrackerTuning>;
}

/**
 * Confidence gates for music whose beat is audible but whose periodicity is diluted by vocals,
 * melody or dense percussion (rap, hardcore melodies, ballads). Measured on the genre
 * excerpts; on four-on-the-floor dance music they also raised DSP F (0.818 -> 0.840), and in
 * its quiet sections they fire only where the reference trackers hear beats. `electronic` keeps
 * the 0.23 gates.
 */
const DENSE_MUSIC_GATES = { recentFloor: 1.05, recentFull: 1.4, salienceFloor: 0.03, salienceFull: 0.15 };

export const STYLE_PROFILES: Record<StyleId, StyleProfile> = {
  auto: {
    id: 'auto',
    label: 'Auto',
    description: 'Adapts to the music. Pick a style if the beat effects run at double or half the speed you feel.',
    tempo: { minBpm: 60, maxBpm: 200, priorBpm: 128, priorOctaves: 0.7 },
    pulse: { mode: 'evidence', maxBpm: 110 },
    fallback: 'accent',
    tracker: DENSE_MUSIC_GATES,
  },
};

export const DEFAULT_STYLE: StyleId = 'auto';
