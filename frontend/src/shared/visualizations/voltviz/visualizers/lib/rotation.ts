/** Fork: one frame's turn, round x and then round y: its sines worked out once, not for each of thousands of points. */
export function rotation(rotX: number, rotY: number): (x: number, y: number, z: number) => [number, number, number] {
  const [sx, cx, sy, cy] = [Math.sin(rotX), Math.cos(rotX), Math.sin(rotY), Math.cos(rotY)];
  return (x, y, z) => {
    const deep = y * sx + z * cx;
    return [x * cy + deep * sy, y * cx - z * sx, deep * cy - x * sy];
  };
}

const middles = new WeakMap<number[][], number[]>();

/** Fork: the mean of a path's points. A turn is linear, so its depth is the mean depth of the turned path. */
export function middleOf(path: number[][]): number[] {
  let middle = middles.get(path);
  if (!middle) {
    middle = [0, 1, 2].map((axis) => path.reduce((sum, point) => sum + point[axis]!, 0) / path.length);
    middles.set(path, middle);
  }
  return middle;
}
