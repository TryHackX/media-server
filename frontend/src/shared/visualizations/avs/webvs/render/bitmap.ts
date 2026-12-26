/** A picture's pixels (RGBA, the top row first); null for one that has no size. */
export function imagePixels(image: HTMLImageElement): ImageData | null {
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth || image.width;
    canvas.height = image.naturalHeight || image.height;
    if (!canvas.width || !canvas.height) {
        return null;
    }
    const context = canvas.getContext("2d")!;
    context.drawImage(image, 0, 0);
    return context.getImageData(0, 0, canvas.width, canvas.height);
}
