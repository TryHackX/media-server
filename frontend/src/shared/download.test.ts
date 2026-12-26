import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { forget } from "../../scripts/test-fakes.mjs";
import { failureText } from "./failure.ts";

const { saveFile } = await import("./download.ts");

const asked: [url: string, method: string | undefined][] = [];
const saved: (string | null)[] = [];
/** A service that answers the question about a file with this status, or not at all. */
function service(status: number | null): void {
  Object.assign(globalThis, { fetch: async (url: string, init?: RequestInit) => {
    asked.push([url, init?.method]);
    if (status === null) throw new TypeError("Failed to fetch");
    return { ok: status < 400, status };
  } });
}

beforeEach(() => {
  forget();
  asked.length = saved.length = 0;
  (Object.getPrototypeOf(document.createElement("a")) as HTMLElement).click = function click(this: HTMLElement) {
    saved.push(this.hasAttribute("download") ? this.getAttribute("href") : "the page itself");
  };
});

test("a file is asked about, then saved, and nothing is left on the page", async () => {
  service(200);
  await saveFile("/v1/files/abc");
  assert.deepEqual([asked, saved, document.body.children.length], [[["/v1/files/abc", "HEAD"]], ["/v1/files/abc"], 0]);
});

test("a refusal is a sentence and the page stays where it is", async () => {
  const said = async (status: number | null): Promise<string> => {
    service(status);
    return saveFile("/v1/files/abc").then(() => "saved", (error: unknown) => failureText(error, "Nie udało się."));
  };
  assert.match(await said(429), /^Masz już tyle pobrań naraz/);
  assert.match(await said(404), /nie ma już na dysku/);
  assert.match(await said(403), /wygasł/);
  assert.match(await said(503), /zajęty/);
  assert.equal(await said(500), "Nie udało się.");
  assert.equal(await said(null), "Brak połączenia z serwerem. Nie udało się.");
  assert.deepEqual(saved, []);
});
