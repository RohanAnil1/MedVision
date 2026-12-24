/** Geometry for drawing findings over a displayed image. */
export type Point2 = [number, number]
export type Point3 = [number, number, number]
export interface ImageGrid { origin: ArrayLike<number>; direction: ArrayLike<number>; spacing: ArrayLike<number> }

/** Pixel (column, row), counted from the centre of the first pixel, to world coordinates. */
export function pixelToWorld(grid: ImageGrid, [column, row]: Point2): Point3 {
  const at = (axis: number) => grid.origin[axis] + grid.direction[axis] * grid.spacing[0] * column + grid.direction[axis + 3] * grid.spacing[1] * row
  return [at(0), at(1), at(2)]
}
export const toPath = (polygons: Point2[][]) => polygons.map(polygon => `M${polygon.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join('L')}Z`).join('')
export type Box = [left: number, top: number, right: number, bottom: number]
export const bounds = (polygons: Point2[][]) => polygons.flat().reduce<Box>(([left, top, right, bottom], [x, y]) =>
  [Math.min(left, x), Math.min(top, y), Math.max(right, x), Math.max(bottom, y)], [Infinity, Infinity, -Infinity, -Infinity])
const meet = (a: Box, b: Box) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]
/** Where a label can stand without covering another mark or label: above its shape or below it. Text is centred on x. */
export function labelPlace(shape: Box, width: number, taken: Box[]): {at: Point2; box: Box} | null {
  const x = (shape[0] + shape[2]) / 2, height = 14
  for (const y of [Math.max(height, shape[1] - 7), shape[3] + height + 4]) {
    const box: Box = [x - width / 2, y - height + 2, x + width / 2, y + 3]
    if (!taken.some(other => meet(box, other))) return {at: [x, y], box}
  }
  return null
}
