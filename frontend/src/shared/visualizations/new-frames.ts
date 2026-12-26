/** Whether a video has a frame that has not been taken yet: a film of 24 frames a second is not sent to the graphics card 144 times. */
export class NewFrames {
  private waiting = true;
  private at = -1;

  public constructor(private readonly video: HTMLVideoElement) {
    this.listen();
  }

  private listen(): void {
    this.video.requestVideoFrameCallback?.(() => {
      this.waiting = true;
      this.listen();
    });
  }

  /** True once for each frame. */
  public take(): boolean {
    const { video } = this;
    if (video.readyState < 2 || !video.videoWidth) return false;
    // A browser that does not tell of its frames: the position, which moves with every one of ours.
    if (typeof video.requestVideoFrameCallback !== "function") this.waiting = video.currentTime !== this.at;
    if (!this.waiting) return false;
    this.waiting = false;
    this.at = video.currentTime;
    return true;
  }
}
