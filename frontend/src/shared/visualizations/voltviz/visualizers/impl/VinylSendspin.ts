// @ts-nocheck — vendored from voltviz 0.35.1 (MIT, see LICENSE-voltviz.txt); kept close to upstream.
// Fork: no React overlay (cover upload); the cover is the playing track's.
import type { ServerStateMetadata } from '../runtime/types';
import dummyCover from '../../images/dummycover.jpg';
import type { VisualizerFactory } from '../runtime/types';
import { cutText, textLines } from '../../../canvas-text';

const FFT_SIZE = 1024;

/** Draws the centre square of `image` into the square at (x, y): a non-square image is cropped, not squashed. */
function drawSquare(ctx: CanvasRenderingContext2D, image: HTMLImageElement, x: number, y: number, size: number): void {
  const side = Math.min(image.width, image.height);
  ctx.drawImage(image, (image.width - side) / 2, (image.height - side) / 2, side, side, x, y, size, size);
}

/**
 * Fork: the blurred backdrop, made once for a cover: shrunk to a few pixels and enlarged in steps.
 * The original's ctx.filter does nothing in Safari, and blurred the whole window in every frame.
 */
function backdropOf(image: HTMLImageElement): HTMLCanvasElement {
  let from: CanvasImageSource = image;
  for (const width of [24, 48, 96, 192, 384]) {
    const next = document.createElement('canvas');
    next.width = width;
    next.height = Math.max(1, Math.round((width * image.height) / image.width));
    const paint = next.getContext('2d')!;
    paint.imageSmoothingQuality = 'high';
    paint.drawImage(from, 0, 0, next.width, next.height);
    from = next;
  }
  return from as HTMLCanvasElement;
}

const VinylSendspin: VisualizerFactory = ({ container, metadata: initialMetadata }) => {
  const wrapper = document.createElement('div');
  wrapper.className = 'w-full h-full relative overflow-hidden bg-[#0f172a]';
  container.appendChild(wrapper);

  const canvas = document.createElement('canvas');
  canvas.className = 'w-full h-full block absolute inset-0 z-10';
  wrapper.appendChild(canvas);
  const ctx = canvas.getContext('2d')!;

  const offCanvas = document.createElement('canvas');
  const offCtx = offCanvas.getContext('2d');

  let currentImage: HTMLImageElement | null = null;
  let backdrop: HTMLCanvasElement | null = null;
  let disposed = false;
  let requestedUrl: string | null = null;
  let uploaded: string | null = null;
  let lastMetadata = initialMetadata;

  // An uploaded image, else the artwork of the Sendspin track, else the dummy cover
  const applyMetadata = (m: ServerStateMetadata | null) => {
    lastMetadata = m;
    const url = uploaded ?? m?.artwork_url ?? dummyCover;
    if (url === requestedUrl) return;
    requestedUrl = url;
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      if (disposed || requestedUrl !== url) return;
      currentImage = img;
      backdrop = backdropOf(img);
    };
    img.onerror = () => {
      if (requestedUrl === url) currentImage = null;
    };
    img.src = url;
  };
  applyMetadata(initialMetadata);
  const setImage = (url: string) => {
    uploaded = url;
    applyMetadata(lastMetadata);
  };

  // Fork: as dense as the screen, and no more than the adapter allows; everything is drawn in CSS pixels.
  let w = 1;
  let h = 1;
  let ratio = 1;

  return {
    resize(width, height, dpr) {
      w = Math.max(1, width);
      h = Math.max(1, height);
      ratio = dpr;
      for (const context of [ctx, offCtx]) {
        if (!context) continue;
        context.canvas.width = Math.round(w * ratio);
        context.canvas.height = Math.round(h * ratio);
        context.setTransform(ratio, 0, 0, ratio, 0, 0);
      }
    },
    metadata: applyMetadata,
    frame({ audio, settings, metadata }) {
      applyMetadata(metadata);
      const currentSettings = settings;

      // The original read time-domain data into a frequencyBinCount-long buffer: first half only
      const bufferLength = FFT_SIZE / 2;
      const dataArray = audio.waveform({ fftSize: FFT_SIZE, smoothing: 0.8 }).subarray(0, bufferLength);

      ctx.clearRect(0, 0, w, h);

      const image = currentImage;

      // 1. Blurred Background
      if (image && backdrop) {
        const scale = Math.max(w / image.width, h / image.height);
        const iw = image.width * scale;
        const ih = image.height * scale;
        ctx.drawImage(backdrop, w / 2 - iw / 2, h / 2 - ih / 2, iw, ih);
        ctx.fillStyle = 'rgba(0, 0, 0, 0.6)';
        ctx.fillRect(0, 0, w, h);
      } else {
        ctx.fillStyle = '#0f172a';
        ctx.fillRect(0, 0, w, h);
      }

      // Fork: a tall window has the cover above, and the sound and the title under it.
      const tall = h > w;
      const coverSize = tall ? Math.min(h * 0.32, w * 0.6) : Math.min(h * 0.5, w * 0.3);
      const coverCenterX = tall ? w / 2 - coverSize * 0.19 : w * 0.25;
      const coverCenterY = tall ? h * 0.32 : h / 2;
      const vinylCenterX = coverCenterX + coverSize * 0.4;
      const vinylRadius = coverSize * 0.48;

      const angle = (performance.now() / 1000) * (33.3 / 60) * Math.PI * 2 * currentSettings.speed;

      // 2. Middle Band
      ctx.fillStyle = 'rgba(15, 23, 42, 0.6)';
      const bandTop = coverCenterY - coverSize * 0.7;
      const bandBottom = coverCenterY + coverSize * 0.7;
      ctx.fillRect(0, bandTop, w, bandBottom - bandTop);

      ctx.strokeStyle = 'rgba(255, 255, 255, 0.05)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, bandTop);
      ctx.lineTo(w, bandTop);
      ctx.moveTo(0, bandBottom);
      ctx.lineTo(w, bandBottom);
      ctx.stroke();

      // Helper to draw Vinyl and Cover
      const drawVinylAndCover = (targetCtx: CanvasRenderingContext2D, isReflection = false) => {
        // Vinyl
        targetCtx.save();
        targetCtx.translate(vinylCenterX, coverCenterY);

        if (!isReflection) {
          targetCtx.shadowColor = 'rgba(0,0,0,0.5)';
          targetCtx.shadowBlur = 20 * ratio;
          targetCtx.shadowOffsetX = 10 * ratio;
          targetCtx.shadowOffsetY = 10 * ratio;
        }

        targetCtx.beginPath();
        targetCtx.arc(0, 0, vinylRadius, 0, Math.PI * 2);
        targetCtx.fillStyle = '#0a0a0a';
        targetCtx.fill();

        targetCtx.shadowColor = 'transparent';

        // Grooves
        targetCtx.strokeStyle = '#1a1a1a';
        targetCtx.lineWidth = 1.5;
        for (let r = vinylRadius * 0.35; r < vinylRadius * 0.95; r += 5) {
          targetCtx.beginPath();
          targetCtx.arc(0, 0, r, 0, Math.PI * 2);
          targetCtx.stroke();
        }

        // Highlights (fixed, non-rotating)
        targetCtx.fillStyle = 'rgba(255, 255, 255, 0.04)';
        targetCtx.beginPath();
        targetCtx.moveTo(0, 0);
        targetCtx.arc(0, 0, vinylRadius, -Math.PI / 8, Math.PI / 8);
        targetCtx.lineTo(0, 0);
        targetCtx.fill();
        targetCtx.beginPath();
        targetCtx.moveTo(0, 0);
        targetCtx.arc(0, 0, vinylRadius, Math.PI - Math.PI / 8, Math.PI + Math.PI / 8);
        targetCtx.lineTo(0, 0);
        targetCtx.fill();

        // Rotating part (Label)
        targetCtx.save();
        targetCtx.rotate(angle);

        targetCtx.beginPath();
        targetCtx.arc(0, 0, vinylRadius * 0.33, 0, Math.PI * 2);
        targetCtx.clip();
        if (image) {
          drawSquare(targetCtx, image, -vinylRadius * 0.33, -vinylRadius * 0.33, vinylRadius * 0.66);
        } else {
          targetCtx.fillStyle = '#1e293b';
          targetCtx.fill();
        }

        // Center hole
        targetCtx.beginPath();
        targetCtx.arc(0, 0, vinylRadius * 0.04, 0, Math.PI * 2);
        targetCtx.fillStyle = '#0a0a0a';
        targetCtx.fill();

        targetCtx.restore(); // End rotating part
        targetCtx.restore(); // End Vinyl

        // Cover
        targetCtx.save();
        targetCtx.translate(coverCenterX, coverCenterY);

        if (!isReflection) {
          targetCtx.shadowColor = 'rgba(0,0,0,0.7)';
          targetCtx.shadowBlur = 30 * ratio;
          targetCtx.shadowOffsetX = -10 * ratio;
          targetCtx.shadowOffsetY = 15 * ratio;
        }

        if (image) {
          drawSquare(targetCtx, image, -coverSize / 2, -coverSize / 2, coverSize);
        } else {
          targetCtx.fillStyle = '#1e293b';
          targetCtx.fillRect(-coverSize / 2, -coverSize / 2, coverSize, coverSize);
          targetCtx.strokeStyle = '#334155';
          targetCtx.lineWidth = 2;
          targetCtx.strokeRect(-coverSize / 2, -coverSize / 2, coverSize, coverSize);
        }
        targetCtx.restore();
      };

      // 3. Reflection
      const coverBottom = coverCenterY + coverSize / 2;
      const reflectionStartY = bandBottom;
      const reflectionOffset = reflectionStartY - coverBottom;

      if (offCtx) {
        offCtx.clearRect(0, 0, w, h);
        offCtx.save();
        offCtx.translate(0, reflectionOffset);
        offCtx.translate(0, coverBottom);
        offCtx.scale(1, -1);
        offCtx.translate(0, -coverBottom);
        drawVinylAndCover(offCtx, true);
        offCtx.restore();

        offCtx.globalCompositeOperation = 'destination-in';
        const maskGrad = offCtx.createLinearGradient(0, reflectionStartY, 0, reflectionStartY + coverSize * 0.8);
        maskGrad.addColorStop(0, 'rgba(0,0,0,0.15)');
        maskGrad.addColorStop(1, 'rgba(0,0,0,0)');
        offCtx.fillStyle = maskGrad;
        offCtx.fillRect(0, reflectionStartY, w, h - reflectionStartY);
        offCtx.globalCompositeOperation = 'source-over';

        ctx.drawImage(offCanvas, 0, 0, w, h);
      }

      // 4. Actual Vinyl and Cover
      drawVinylAndCover(ctx, false);

      // 5. Waveform
      const waveStartX = tall ? w * 0.08 : vinylCenterX + vinylRadius + w * 0.05;
      const waveEndX = tall ? w * 0.92 : w * 0.9;
      const waveCenterY = tall ? bandBottom + coverSize * 0.45 : coverCenterY;
      const waveWidth = waveEndX - waveStartX;
      const numBars = 150;
      const barSpacing = waveWidth / numBars;

      ctx.strokeStyle = '#e2e8f0';
      ctx.lineWidth = Math.max(1.5, barSpacing * 0.6);
      ctx.lineCap = 'round';

      ctx.beginPath();
      for (let i = 0; i < numBars; i++) {
        const dataIdx = Math.floor((i / numBars) * bufferLength);
        const val = (dataArray[dataIdx] - 128) / 128;

        const windowMultiplier = Math.sin((i / (numBars - 1)) * Math.PI);
        let barHeight = Math.abs(val) * (coverSize * (tall ? 0.35 : 0.6)) * currentSettings.sensitivity * currentSettings.scale;
        barHeight *= windowMultiplier;
        if (barHeight < 2) barHeight = 2;

        const bx = waveStartX + i * barSpacing;
        ctx.moveTo(bx, waveCenterY - barHeight);
        ctx.lineTo(bx, waveCenterY + barHeight);
      }
      ctx.stroke();

      // 6. Song title and artist overlay
      const title = metadata?.title;
      const artist = metadata?.artist;
      if (title || artist) {
        const textX = waveStartX;
        const textWidth = w * 0.96 - textX;
        let textY = tall ? waveCenterY + coverSize * 0.45 : coverCenterY + coverSize * 0.45;

        ctx.textBaseline = 'top';
        ctx.textAlign = 'left';

        if (title) {
          const titleSize = Math.max(14, coverSize * 0.09);
          ctx.font = `bold ${titleSize}px Inter, system-ui, sans-serif`;
          ctx.fillStyle = 'rgba(255, 255, 255, 0.9)';
          for (const line of textLines(ctx, title, textWidth, 2)) {
            ctx.fillText(line, textX, textY);
            textY += titleSize * 1.22;
          }
        }
        if (artist) {
          ctx.font = `${Math.max(12, coverSize * 0.065)}px Inter, system-ui, sans-serif`;
          ctx.fillStyle = 'rgba(255, 255, 255, 0.5)';
          ctx.fillText(cutText(ctx, artist, textWidth), textX, textY);
        }
      }
    },
    dispose() {
      disposed = true;
      currentImage = null;
      backdrop = null;
      offCanvas.width = 0;
      offCanvas.height = 0;
      wrapper.remove();
    },
    api: { setImage },
  };
};

export default VinylSendspin;

