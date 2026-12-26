import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { beforeEach, test } from "node:test";

import { clock, FakeNode, forget, network, settled } from "../../scripts/test-fakes.mjs";

Object.assign(document, { head: new FakeNode("head") });
const { mountCaptcha } = await import("./captcha.ts");
const { apiBase } = await import("./config.ts");

const PUZZLE = `${apiBase}?action=captcha_challenge`;
beforeEach(() => {
  forget();
  document.body.replaceChildren();
  document.head.replaceChildren();
});

test("a puzzle solved before a long pause is solved anew, because the server takes it for ten minutes", async () => {
  const salt = "a.b.";
  network.files.set(PUZZLE, { challenge: { algorithm: "SHA-256", challenge: createHash("sha256").update(`${salt}3`).digest("hex"), salt, maxnumber: 9, signature: "s" } });
  const widget = mountCaptcha("pow", "")!;
  await settled(5);
  assert.notEqual(await widget.token("login"), "");
  await clock.step(7 * 60_000);
  await widget.token("login");
  assert.equal(network.asked.length, 1);
  await clock.step(2 * 60_000);
  assert.notEqual(await widget.token("login"), "");
  assert.equal(network.asked.length, 2);
});

test("a provider's script that stays silent is named after ten seconds, and one that comes late still draws its puzzle", async () => {
  const widget = mountCaptcha("turnstile", "public")!;
  document.body.append(widget.element);
  await clock.step(9_000);
  assert.equal(widget.trouble(), "");
  await clock.step(1_500);
  assert.match(widget.trouble(), /Wyłącz blokowanie reklam/);
  assert.ok(widget.element.querySelector("button"));

  const drawn: unknown[] = [];
  const scope = globalThis as unknown as Record<string, unknown>;
  scope.turnstile = { render: (element: unknown) => { drawn.push(element); return 1; }, getResponse: () => "solved", reset: () => undefined };
  (scope.__tryhackxCaptchaReady_turnstile as () => void)();
  await settled(5);
  assert.deepEqual([widget.trouble(), drawn.length, widget.element.querySelector("button"), await widget.token("login")], ["", 1, null, "solved"]);
});

test("a script that failed is asked for again by the button", async () => {
  const widget = mountCaptcha("hcaptcha", "public")!;
  document.body.append(widget.element);
  const scripts = (): Element[] => [...document.head.children].filter((node) => node.tagName === "SCRIPT");
  scripts()[0]!.dispatchEvent(new Event("error"));
  await settled(5);
  assert.notEqual(widget.trouble(), "");
  widget.element.querySelector<HTMLButtonElement>("button")!.click();
  await settled(5);
  assert.deepEqual([scripts().length, widget.trouble()], [2, ""]);
});
