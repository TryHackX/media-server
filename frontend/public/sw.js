/*
 * Offline shell, and nothing more: the application opens without a network and says so. Four rules. Documents go
 * to the network first, because a cached page names the files of the build it came from. Offline, a page is
 * answered with its own copy, kept under its path alone and only with every file it starts with, or with the
 * offline page, never with another page's: the start page served at the sign-in address reloads for ever. Hashed
 * files stay cached while a kept page can still ask for them. Media, the API and other programs on the host are
 * never touched.
 */

const VERSION = "shell-v4";
const SHELL_CACHE = `tryhackx-media-${VERSION}`;
const ASSET_CACHE = `tryhackx-media-assets-${VERSION}`;
/** A ceiling for the asset cache whatever else happens (one build is about 210 files). */
const ASSET_LIMIT = 700;

/* Where the application lives, read from the address of this worker: a wrong base would make it ignore every request. */
const BASE = new URL("./", self.location.href).pathname;

/** Every page of the application, by its address under the base (a test holds this against the build's own list). */
const PAGES = ["", "music/", "movies/", "collections/", "account/", "admin/", "login/", "guest/"];
/** The ones worth having before they were ever opened. */
const SHELL = ["", "music/", "movies/", "collections/", "account/"].map((page) => BASE + page);

const OFFLINE_PAGE = `<!doctype html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Brak połączenia · TryHackX Media</title>
<style>body{margin:0;display:grid;min-height:100vh;place-items:center;background:#0b0f14;color:#e6edf3;
font:16px/1.5 system-ui,sans-serif;text-align:center;padding:2rem}h1{font-size:1.25rem;margin:0 0 .5rem}
p{margin:0;color:#9fb0c0}</style></head><body><div><h1>Brak połączenia z serwerem</h1>
<p>Biblioteka jest dostępna tylko wtedy, gdy serwer domowy jest w zasięgu.</p></div></body></html>`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      // A missing page must not fail the whole install: the shell is a
      // convenience, and half of it is better than none of it.
      .then((cache) => Promise.allSettled(SHELL.map((url) => cache.add(url))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names.filter((name) => name.startsWith("tryhackx-media-") && name !== SHELL_CACHE && name !== ASSET_CACHE)
          .map((name) => caches.delete(name))
      ))
      .then(() => self.clients.claim())
  );
});

function isImmutableAsset(url) {
  // Built files carry a content hash in the name, so the name is the version.
  if (url.pathname.startsWith(`${BASE}assets/`)) return true;
  // The theme's boot script carries its hash in the query instead (the build
  // writes the tag: scripts/theme-boot.mjs). Every page loads it before its
  // first paint, so offline it has to come from here like any other script.
  return url.pathname === `${BASE}theme-boot.js` && url.searchParams.has("v");
}

/**
 * The address a page's copy is kept under — its path, without the query — or
 * null for an address that is none of this application's pages. Every profile
 * (`account/<name>/`) is the one account page.
 */
function pageKey(url) {
  if (!url.pathname.startsWith(BASE)) return null;
  const page = url.pathname.slice(BASE.length);
  if (page.startsWith("account/")) return `${url.origin}${BASE}account/`;
  return PAGES.includes(page) ? url.origin + url.pathname : null;
}

/** The built files a page starts with. */
function startFiles(html) {
  return Array.from(new Set(html.match(/assets\/[\w.~-]+\.(?:js|css)/g) ?? [])).sort();
}

/** Keep a page that just arrived from the network, and notice a new build. */
async function keepPage(key, response) {
  const cache = await caches.open(SHELL_CACHE);
  const kept = await cache.match(key);
  const before = kept ? startFiles(await kept.text()).join() : "";
  const now = startFiles(await response.clone().text()).join();
  await cache.put(key, response);
  if (before !== "" && before !== now) await dropUnreachable(cache);
}

/** Every built file a kept page leads to stays, by way of the scripts and styles that name it; the rest goes. */
async function dropUnreachable(pages) {
  const assets = await caches.open(ASSET_CACHE);
  const unreached = new Map((await assets.keys()).map((request) => [request.url.split("/").pop(), request]));
  const texts = await Promise.all((await pages.keys()).map(async (page) => (await pages.match(page)).text()));
  while (texts.length > 0) {
    for (const name of texts.pop().match(/[\w.~-]+\.\w+(?:\?v=\w+)?/g) ?? []) {
      const request = unreached.get(name);
      if (!request) continue;
      unreached.delete(name);
      if (/\.(?:js|css)$/.test(name)) texts.push(await (await assets.match(request)).text());
    }
  }
  await Promise.all(Array.from(unreached.values(), (request) => assets.delete(request)));
}

async function keepAsset(request, response) {
  const cache = await caches.open(ASSET_CACHE);
  await cache.put(request, response);
  const keys = await cache.keys();
  // Oldest first is the order the Cache API lists them in.
  if (keys.length > ASSET_LIMIT) await Promise.all(keys.slice(0, keys.length - ASSET_LIMIT).map((key) => cache.delete(key)));
}

async function offlineCopy(key) {
  const copy = await caches.match(key);
  if (copy) {
    const files = startFiles(await copy.clone().text());
    const held = await Promise.all(files.map((file) => caches.match(new URL(BASE + file, key).href)));
    if (held.every(Boolean)) return copy;
  }
  return new Response(OFFLINE_PAGE, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (isImmutableAsset(url)) {
    event.respondWith(
      caches.match(request).then((hit) => hit ?? fetch(request).then((response) => {
        if (response.ok) event.waitUntil(keepAsset(request, response.clone()).catch(() => undefined));
        return response;
      }))
    );
    return;
  }

  const key = request.mode === "navigate" || request.destination === "document" ? pageKey(url) : null;
  if (key === null) return;
  event.respondWith(
    fetch(request).then((response) => {
      const html = (response.headers.get("Content-Type") ?? "").startsWith("text/html");
      if (response.ok && html) event.waitUntil(keepPage(key, response.clone()).catch(() => undefined));
      return response;
    }, () => offlineCopy(key))
  );
});
