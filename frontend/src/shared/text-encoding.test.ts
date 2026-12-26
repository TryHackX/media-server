import assert from "node:assert/strict";
import { test } from "node:test";

import { decodeText } from "./text-encoding.ts";

test("subtitles and notes read in the letters they were written in", () => {
  const words = "Zażółć gęślą jaźń";
  const utf8 = [...Buffer.from(words, "utf8")];
  const little = [...Buffer.from(words, "utf16le")];
  const big = little.map((_, index) => little[index ^ 1]!);
  const windows = [0x5a, 0x61, 0xbf, 0xf3, 0xb3, 0xe6, 0x20, 0x67, 0xea, 0x9c, 0x6c, 0xb9, 0x20, 0x6a, 0x61, 0x9f, 0xf1];
  for (const bytes of [utf8, [0xef, 0xbb, 0xbf, ...utf8], [0xff, 0xfe, ...little], [0xfe, 0xff, ...big], windows]) {
    assert.equal(decodeText(Uint8Array.from(bytes)), words);
  }
  assert.equal(decodeText(new Uint8Array()), "");
});
