export function within(ms: number): AbortSignal {
  const control = new AbortController();
  window.setTimeout(() => control.abort(), ms);
  return control.signal;
}
