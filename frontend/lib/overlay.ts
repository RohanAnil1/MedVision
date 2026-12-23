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
/** Topmost point of a drawn shape, where its label goes. */
export const anchor = (polygons: Point2[][]) => polygons.flat().reduce<Point2>((best, point) => point[1] < best[1] ? point : best, [0, Infinity])
