// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
/**
 * Shared helpers for the raw WebGPU visualizers (Blob Tracker, Daybreak, Oscilloscope, Pulsar): flag
 * constants and shader compilation with readable errors. Fork: instead of upstream's notice drawn
 * when WebGPU is missing or lost, DeviceLost, on which the adapter starts the visualization again.
 */
export class DeviceLost extends Error {}

// WebGPU flag values (the constants are not in TypeScript's DOM lib).
export const BUF = { MAP_READ: 0x1, COPY_SRC: 0x4, COPY_DST: 0x8, UNIFORM: 0x40, STORAGE: 0x80 } as const;
export const TEX = { COPY_DST: 0x2, TEXTURE_BINDING: 0x4, RENDER_ATTACHMENT: 0x10 } as const;
export const MAP_READ = 0x1;

/** Compile a WGSL module; throws with line:column messages when it does not compile. */
export async function compileShader(device: GPUDevice, code: string, label: string): Promise<GPUShaderModule> {
  const m = device.createShaderModule({ code, label });
  const info = await m.getCompilationInfo();
  const errs = info.messages.filter(x => x.type === 'error');
  if (errs.length) throw new Error(`${label}: ${errs.map(e => `${e.lineNum}:${e.linePos} ${e.message}`).join('; ')}`);
  return m;
}
