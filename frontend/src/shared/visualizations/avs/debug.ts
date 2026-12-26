/** What this project's tests and its author's comparison page (not in the repository) may set on `window`. */
interface Switches {
  /** Hands the engine over (`__avsMain`) and draws a frame when told to (`__avsStep(time)`). */
  __avsExpose?: boolean;
  __avsMain?: unknown;
  __avsStep?: (time: number) => boolean;
  /** AVS 2.81's own dice (webvs/avsRandom.ts), and with them the exact Grain, or that alone. */
  __avsTestRandom?: boolean;
  __avsGrainExact?: boolean;
  /** Movement's tables are made here and now, not in a worker. */
  __avsSynchronousTables?: boolean;
  /** `false` takes the other way to the same picture: whole frames, pixel lists, the processor. */
  __avsApeAdditive?: boolean;
  __avsCpuRun?: boolean;
  __avsPlotterFast?: boolean;
  __avsTexerGpu?: boolean;
  /** Code as closures only (`false`), as WebAssembly from its first run, without the analyser's memory (`false`). */
  __avsEelWasm?: boolean;
  __avsEelWasmSync?: boolean;
  __avsEelWasmVis?: boolean;
  /** Filled in: how the code of each effect went, and every memory made for it. */
  __avsEelWasmStats?: Record<string, number>;
  __avsEelWasmHeaps?: unknown[];
}

/** The switches; a built site has none, whatever is set on `window`. */
export const debug: Switches = (import.meta as { env?: { PROD?: boolean } }).env?.PROD ? {} : (globalThis as Switches);
