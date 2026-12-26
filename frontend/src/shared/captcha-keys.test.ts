import assert from "node:assert/strict";
import test from "node:test";

import { CaptchaKeys } from "./captcha-keys.ts";

const EMPTY = { site: "", secret: "" };
const PROVIDERS = ["recaptcha", "recaptcha_v3", "hcaptcha", "turnstile"] as const;

test("opening the panel shows the stored key, and saving without touching it sends no key", () => {
  for (const provider of PROVIDERS) {
    const keys = new CaptchaKeys({ [provider]: `public-${provider}` });
    const shown = keys.choose(provider, EMPTY);
    assert.deepEqual(shown, { site: `public-${provider}`, secret: "" });
    assert.deepEqual(keys.changes(shown), { patch: {}, removed: [] });
  }
});

test("looking at another provider and coming back changes nothing", () => {
  const keys = new CaptchaKeys({ turnstile: "public-t", hcaptcha: "public-h" });
  let shown = keys.choose("turnstile", EMPTY);
  for (const provider of ["none", "hcaptcha", "pow", "recaptcha", "turnstile"]) shown = keys.choose(provider, shown);
  assert.equal(shown.site, "public-t");
  assert.deepEqual(keys.changes(shown), { patch: {}, removed: [] });
});

test("a typed key is kept while another provider is looked at, and sent under its own name", () => {
  const keys = new CaptchaKeys({ turnstile: "public-t" });
  keys.choose("recaptcha", EMPTY);
  const shown = keys.choose("turnstile", { site: " new-r ", secret: "secret-r" });
  assert.deepEqual(keys.choose("recaptcha", shown), { site: "new-r", secret: "secret-r" });
  assert.deepEqual(keys.changes({ site: "new-r", secret: "secret-r" }), {
    patch: { captcha_site_key_recaptcha: "new-r", captcha_secret_key_recaptcha: "secret-r" }, removed: []
  });
});

test("an emptied key is sent and named as removed, and after a save the form starts from what is stored", () => {
  const keys = new CaptchaKeys({ hcaptcha: "public-h" });
  keys.choose("hcaptcha", EMPTY);
  assert.deepEqual(keys.changes(EMPTY), { patch: { captcha_site_key_hcaptcha: "" }, removed: ["hcaptcha"] });
  keys.saved({ hcaptcha: "" });
  assert.deepEqual(keys.choose("hcaptcha", { site: "left over", secret: "left over" }), EMPTY);
  assert.deepEqual(keys.changes(EMPTY), { patch: {}, removed: [] });
});
