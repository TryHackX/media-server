import assert from "node:assert/strict";
import { test } from "node:test";

import "../../scripts/test-fakes.mjs";
import { stub } from "../../scripts/test-hooks.mjs";

stub(new URL("./dialog.ts", import.meta.url), { createDialog: () => ({ open: () => undefined, close: () => undefined }) });
stub(new URL("./toast.ts", import.meta.url), { showToast: () => undefined });
const { copyText } = await import("./clipboard.ts");

/** A page without HTTPS: no clipboard of its own, and an old command that says whether it worked. */
function insecurePage(works: boolean): { copied: string[]; button: HTMLElement } {
  const copied: string[] = [];
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: {} });
  const button = document.createElement("button");
  document.body.append(button);
  const focusable = Object.getPrototypeOf(button) as HTMLElement;
  focusable.focus = function focus(this: HTMLElement) { Object.assign(document, { activeElement: this }); };
  Object.assign(focusable, { select(this: HTMLElement) { this.focus(); } });
  button.focus();
  Object.assign(document, { execCommand: () => {
    copied.push(document.body.querySelector("textarea")?.value ?? "nothing");
    return works;
  } });
  return { copied, button };
}

test("a browser that refuses to copy is not reported as one that copied", async () => {
  const { copied, button } = insecurePage(false);
  await assert.rejects(copyText("kody"), { name: "NotAllowedError" });
  assert.deepEqual([copied, document.body.querySelector("textarea")], [["kody"], null]);
  assert.equal(document.activeElement, button);
});

test("after copying the focus is back where it was", async () => {
  const { copied, button } = insecurePage(true);
  await copyText("adres");
  assert.deepEqual(copied, ["adres"]);
  assert.equal(document.activeElement, button);
});
