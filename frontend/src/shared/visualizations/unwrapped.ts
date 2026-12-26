/** What a UMD bundle of an ES module holds, from under its one to three `default`s; `key` is something it is known by. */
export function unwrapped(module: unknown, key = ""): Record<string, unknown> {
  let value = module;
  for (let depth = 0; depth < 3 && value && typeof value === "object" && !(key in value) && "default" in value; depth += 1) {
    value = (value as { default: unknown }).default;
  }
  return (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
}
