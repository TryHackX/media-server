/**
 * Where a sign-in may send the reader on: the `next` it was given, only when that is a page of this application on
 * this origin. Anybody can write it, so it is resolved as the browser will resolve it (`/\host` is another origin)
 * before it is compared.
 */
export function safeLanding(next: string | null, origin: string, base: string, signInPath: string, home: string): string {
  if (!next) return home;
  let url: URL;
  try {
    url = new URL(next, origin);
  } catch {
    return home;
  }
  if (url.origin !== origin || url.pathname.startsWith("//") || !url.pathname.startsWith(base) || url.pathname === signInPath) {
    return home;
  }
  return url.pathname + url.search + url.hash;
}
