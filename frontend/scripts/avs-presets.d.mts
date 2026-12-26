import type { Plugin } from "vite";

/**
 * `directory` is relative to the Vite root (frontend/) unless absolute; `videos` is the folder of
 * the AVI effect's clips (frame atlases mirroring the packs), if any.
 */
export declare function avsPresets(options: { directory: string; resources: string; videos?: string }): Plugin;
