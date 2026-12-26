// Part of this project's webvs fork (MIT), not upstream.
/**
 * Grain with AVS's own dice (Native.ts has the player's): a table of 491 random bytes, walked
 * through the lit pixels in their order (grainDice.ts), over a bitmask of them that the GPU packs
 * and a shader that applies the bytes (grainMask.ts), or over the frame itself when the processor
 * holds it (cpuFrameRun.ts, after a Super Scope or Texer II).
 */
import { grainRand, grainRandState, setGrainRandState } from "../avsRandom";
import { simpleBlend } from "../avsSupport";
import { cpuFrameRun } from "../cpuFrameRun";
import { GRAIN_ADDITIVE, GRAIN_AVERAGE, GRAIN_REPLACE, GrainDice, grainMoving, grainMovingWasm } from "./grainDice";
import { GrainMask } from "./grainMask";

export class GrainWalk {
    private dice = new GrainDice(grainRand);
    private mask: GrainMask | null = null;

    constructor(private main, private opts) {}

    /** The place in the table moves on every frame (rand() % 300), of static grain too. */
    public frame() {
        this.dice.frame(grainRand);
    }

    /** Moving grain over the current frame of `tsm`. */
    public draw(tsm, width: number, height: number) {
        const run = cpuFrameRun(this.main);
        try {
            const amount = Math.max(0, Math.min(100, Math.trunc(Number(this.opts.amount) || 0)));
            const mode = simpleBlend(this.opts.blendMode);
            const blend = mode === "ADDITIVE" ? GRAIN_ADDITIVE : mode === "AVERAGE" ? GRAIN_AVERAGE : GRAIN_REPLACE;
            const limit = Math.floor((amount * 255) / 100);
            // rand() inside WebAssembly: the comparison page's Grain generator (its state handed
            // over and back), otherwise any seed; grainRand itself in JavaScript.
            const state = grainRandState();
            const seed = state === null ? (Math.random() * 4294967296) >>> 0 : state;
            let after: number;
            if (run.holds(tsm, width, height)) {
                after = grainMovingWasm(run.pixels32, width * height, this.dice, seed, limit, blend);
                if (after < 0) {
                    grainMoving(run.pixels32, width * height, this.dice, grainRand, limit, blend);
                }
                run.changed();
            } else {
                run.flush();
                this.mask ||= new GrainMask(this.main.getRctx(), mode);
                after = this.mask.draw(tsm, width, height, this.dice, limit, seed, grainRand);
            }
            if (after >= 0 && state !== null) {
                setGrainRandState(after);
            }
        } finally {
            run.finish(this.main);
        }
    }

    public destroy() {
        this.mask?.destroy();
        this.mask = null;
    }
}
