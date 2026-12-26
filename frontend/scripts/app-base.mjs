/** Where the site lives on its host, from MEDIA_APP_BASE: `/`, or a path such as `/media-next/`. */
export function appBase(value) {
  const base = (value || "/").replace(/\/*$/, "/");
  if (!/^\/(?:[\w.~-]+\/)*$/.test(base)) {
    throw new Error(`MEDIA_APP_BASE must be a path such as /media-next/, not ${value} (in Git Bash put MSYS_NO_PATHCONV=1 before the command)`);
  }
  return base;
}
