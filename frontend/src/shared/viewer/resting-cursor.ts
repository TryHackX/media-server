const REST_MS = 2800;

export function restCursor(area: HTMLElement, signal?: AbortSignal): void {
  let timer = 0;
  let place = "";
  const wake = (): void => {
    window.clearTimeout(timer);
    area.classList.remove("is-cursor-resting");
  };
  area.addEventListener("pointermove", (event) => {
    const now = `${event.screenX} ${event.screenY}`;
    if (event.pointerType !== "mouse" || now === place) return;
    place = now;
    wake();
    timer = window.setTimeout(() => area.classList.add("is-cursor-resting"), REST_MS);
  }, { signal });
  area.addEventListener("pointerleave", () => {
    place = "";
    wake();
  }, { signal });
  signal?.addEventListener("abort", wake);
}
