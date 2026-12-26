/** Numbers that come in the same order every time, for tests: each call gives a whole one below its limit. */
export function lcg(seed) {
  let state = seed >>> 0;
  return (limit) => {
    state = (Math.imul(state, 1103515245) + 12345) >>> 0;
    return (state >>> 8) % limit;
  };
}
