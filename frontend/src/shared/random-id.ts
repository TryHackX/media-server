/**
 * A random identifier: `bytes` random bytes as lowercase hex (32 characters by default). `crypto.randomUUID()`
 * would be the obvious call, and it exists only in a secure context — HTTPS or localhost.
 */
export function randomId(bytes = 16): string {
  const values = crypto.getRandomValues(new Uint8Array(Math.max(1, Math.floor(bytes))));
  let text = "";
  for (const value of values) text += value.toString(16).padStart(2, "0");
  return text;
}
