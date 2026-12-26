/** The track playing, as its tags have it; either may be empty. */
export interface Track {
  title: string;
  artist: string;
}

/** Both on one line, as the player writes them. */
export function trackLine({ title, artist }: Track): string {
  return [title, artist].filter(Boolean).join(" — ");
}

/**
 * The cover of the track playing: its address, null when it has none, undefined until that is known.
 *
 * It is read off the picture in the player's dock, which knows: the address alone does not say, for
 * a track without a cover has one too, and the server answers it with nothing.
 */
export function trackCover(): string | null | undefined {
  const image = document.querySelector<HTMLImageElement>(".audio-dock__artwork-image");
  if (image?.src) return !image.complete ? undefined : image.naturalWidth > 0 ? image.currentSrc || image.src : null;
  const session = "mediaSession" in navigator ? navigator.mediaSession.metadata : null;
  return session?.artwork.find((entry) => entry.src)?.src ?? null;
}
