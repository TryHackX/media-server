import assert from "node:assert/strict";
import { test } from "node:test";

import { convertedUrl, isForeign } from "./audio-kinds.ts";

test("a browser is asked about the sound itself, and only about a file whose kind is known", () => {
  const asked: string[] = [];
  const media = { canPlayType: (kind: string) => { asked.push(kind); return kind === "audio/mp4" ? "maybe" : ""; } } as unknown as HTMLMediaElement;
  assert.equal(isForeign(media, { mime_type: "audio/mp4", audio_codec: "aac" }), false);
  assert.equal(isForeign(media, { mime_type: "audio/mp4", audio_codec: "alac" }), true);
  assert.equal(isForeign(media, { mime_type: "audio/x-ms-wma" }), true);
  assert.equal(isForeign(media, { mime_type: null }), false);
  assert.deepEqual(asked, ["audio/mp4", 'audio/mp4; codecs="alac"', "audio/x-ms-wma"]);
  assert.equal(convertedUrl("/media-transfer/v1/files/abc"), "/media-transfer/v1/audio/abc");
});
