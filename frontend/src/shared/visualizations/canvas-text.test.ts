import assert from "node:assert/strict";
import { test } from "node:test";

import { cutText, textLines } from "./canvas-text.ts";

/** Every letter ten pixels wide. */
const context = { measureText: (text: string) => ({ width: Array.from(text).length * 10 }) } as CanvasRenderingContext2D;

test("text that fits stays, a longer one is cut to the width", () => {
  assert.equal(cutText(context, "Short", 50), "Short");
  assert.equal(cutText(context, "Longer title", 80), "Longer…");
  assert.equal(cutText(context, "ABBA 😀😀😀", 70), "ABBA 😀…", "a letter of two halves is never cut in two");
  assert.equal(cutText(context, "Anything", 5), "…");
});

test("a title breaks between words, and only its last line is cut", () => {
  assert.deepEqual(textLines(context, "One", 100, 2), ["One"]);
  assert.deepEqual(textLines(context, "Symphony No. 9 in D minor", 140, 2), ["Symphony No. 9", "in D minor"]);
  assert.deepEqual(textLines(context, "Symphony No. 9 in D minor, Op. 125", 140, 2), ["Symphony No. 9", "in D minor, O…"]);
  assert.deepEqual(textLines(context, "Donaudampfschifffahrt again", 100, 2), ["Donaudamp…"]);
  assert.deepEqual(textLines(context, "  ", 100, 2), []);
});
