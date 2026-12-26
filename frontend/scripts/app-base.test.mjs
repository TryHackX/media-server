import assert from "node:assert/strict";
import test from "node:test";

import { appBase } from "./app-base.mjs";

test("the site lives at the root or under a path, with one slash at its end", () => {
  assert.equal(appBase(undefined), "/");
  assert.equal(appBase(""), "/");
  assert.equal(appBase("/"), "/");
  assert.equal(appBase("/media-next"), "/media-next/");
  assert.equal(appBase("/dom/media-next//"), "/dom/media-next/");
});

test("a value that is no path stops the build instead of making a page that cannot find its scripts", () => {
  for (const wrong of ["media-next", "C:/Program Files/Git/media-next/", "https://example.org/", "//example.org/", "/media next/"]) {
    assert.throws(() => appBase(wrong), /MEDIA_APP_BASE must be a path/, wrong);
  }
});
