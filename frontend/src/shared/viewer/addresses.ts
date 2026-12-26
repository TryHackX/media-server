export function compatibleUrl(source: string, startSeconds: number, audioTrack: number, audioProfile: string, videoProfile: string, streamId: string): string {
  const url = new URL(source, window.location.origin);
  if (startSeconds > 0) url.searchParams.set("start_seconds", startSeconds.toFixed(3));
  else url.searchParams.delete("start_seconds");
  url.searchParams.set("audio_track", String(audioTrack));
  url.searchParams.delete("subtitle_track");
  url.searchParams.set("audio_profile", audioProfile);
  url.searchParams.set("video_profile", videoProfile);
  url.searchParams.set("stream_id", streamId);
  return url.href;
}

export function compatibleKeyframeUrl(source: string, startSeconds: number, videoProfile: string): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/stereo-keyframe/");
  url.search = "";
  url.searchParams.set("start_seconds", startSeconds.toFixed(3));
  url.searchParams.set("video_profile", videoProfile);
  return url.href;
}

export function compatibleInfoUrl(source: string): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/stereo-info/");
  url.search = "";
  return url.href;
}

export function compatibleCancelUrl(source: string, streamId: string): string {
  const url = new URL(source, window.location.origin);
  url.search = "";
  url.searchParams.set("stream_id", streamId);
  return url.href;
}

export function subtitleUrl(source: string, subtitleTrack: number, startSeconds: number): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/subtitles/");
  url.search = "";
  url.searchParams.set("subtitle_track", String(subtitleTrack));
  if (startSeconds > 0) url.searchParams.set("start_seconds", startSeconds.toFixed(3));
  return url.href;
}

/** When each cue of a picture subtitle appears, and what to fetch for it. */
export function subtitlePicturesUrl(source: string, subtitleTrack: number): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/subtitle-pictures/");
  url.search = "";
  url.searchParams.set("subtitle_track", String(subtitleTrack));
  return url.href;
}

export function subtitlePictureUrl(source: string, subtitleTrack: number, frame: string): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/subtitle-picture/");
  url.search = "";
  url.searchParams.set("subtitle_track", String(subtitleTrack));
  url.searchParams.set("frame", frame);
  return url.href;
}
