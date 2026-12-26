/**
 * One Winamp AVS preset (`.avs`) as the JSON webvs reads, by webvsc (MIT, ./webvsc). Run as a worker
 * by avs-presets.mjs: one { key, path, name } at a time, answered with { key, preset } or
 * { key, error }; { done: true } ends it.
 */
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { isMainThread, parentPort, workerData } from "node:worker_threads";

const { convertBlob } = createRequire(import.meta.url)("./webvsc/browser.js");

const FONT_WEIGHTS = {
  DONTCARE: 0, THIN: 100, EXTRALIGHT: 200, LIGHT: 300, REGULAR: 400,
  MEDIUM: 500, SEMIBOLD: 600, BOLD: 700, EXTRABOLD: 800, BLACK: 900
};

/**
 * webvsc skips the font size of a Text effect (LOGFONT.lfHeight). It sits 28
 * bytes before the font name in the preset, where the weight 16 bytes after it
 * confirms the place; each Text effect is looked up in order.
 */
export function addFontHeights(raw, preset) {
  let from = 0;
  const visit = (components) => {
    for (const component of components ?? []) {
      if (component.type === "Text" && typeof component.fontName === "string" && component.fontName) {
        const name = Buffer.from(component.fontName + "\0", "latin1");
        const weight = FONT_WEIGHTS[String(component.weight).toUpperCase()];
        for (let at = raw.indexOf(name, from); at >= 28; at = raw.indexOf(name, at + 1)) {
          if (weight === undefined || raw.readInt32LE(at - 12) === weight) {
            const height = raw.readInt32LE(at - 28);
            if (height !== 0 && Math.abs(height) <= 400) component.fontHeight = height;
            from = at + name.length;
            break;
          }
        }
      }
      if (component.components) visit(component.components);
    }
  };
  visit(preset.components);
  return preset;
}

/** One `.avs` file's bytes as webvs's JSON; throws when webvsc cannot read it. */
export function convertPreset(raw, name) {
  let failure = "";
  const error = console.error;
  // webvsc catches what stops it reading, prints it and returns what it had so far: that fails
  // the preset here. Its other messages (a field it does not know) are only printed.
  console.error = (message) => {
    // An Error, or webvsc's own ConvertException (not an Error subclass).
    if (message instanceof Error || message?.name === "ConvertException") failure ||= String(message.message);
  };
  let preset;
  try {
    preset = convertBlob(new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength), name, undefined, { quiet: true });
  } finally {
    console.error = error;
  }
  if (failure || !preset || !Array.isArray(preset.components)) throw new Error(failure || "not an AVS preset");
  return addFontHeights(raw, JSON.parse(JSON.stringify(preset)));
}

if (!isMainThread && workerData?.task === "convert") {
  parentPort.on("message", (job) => {
    if (job.done) process.exit(0);
    try {
      parentPort.postMessage({ key: job.key, preset: convertPreset(readFileSync(job.path), job.name) });
    } catch (error) {
      parentPort.postMessage({ key: job.key, error: error instanceof Error ? error.message : String(error) });
    }
  });
}
