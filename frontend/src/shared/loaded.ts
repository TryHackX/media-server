const LOW_SECONDS = 15;

type Media = Pick<HTMLMediaElement, "buffered" | "currentTime" | "duration">;

export function loadedAhead({ buffered, currentTime }: Media): number | null {
  if (!buffered?.length) return null;
  for (let index = 0; index < buffered.length; index += 1) {
    if (buffered.start(index) <= currentTime + 0.5 && buffered.end(index) >= currentTime) return buffered.end(index) - currentTime;
  }
  return 0;
}

export function loadedSeconds({ buffered }: Pick<HTMLMediaElement, "buffered">): number {
  let seconds = 0;
  for (let index = 0; index < buffered.length; index += 1) seconds += buffered.end(index) - buffered.start(index);
  return seconds;
}

export function loadedToEnd(media: Media): boolean {
  const ahead = loadedAhead(media);
  return ahead !== null && media.currentTime + ahead >= media.duration - 1;
}

export function runsLow(media: Media): boolean {
  const ahead = loadedAhead(media);
  return ahead !== null && ahead < LOW_SECONDS && !loadedToEnd(media);
}
