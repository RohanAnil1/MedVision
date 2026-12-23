import { describe, expect, it } from 'vitest'
import { anchor, pixelToWorld, toPath, type Point2 } from './overlay'

describe('finding overlay geometry', () => {
  it('places pixel centres on an axis-aligned grid', () => {
    const grid = {origin: [10, 20, 30], direction: [1, 0, 0, 0, 1, 0, 0, 0, 1], spacing: [3, 2, 1]}
    expect(pixelToWorld(grid, [0, 0])).toEqual([10, 20, 30])
    expect(pixelToWorld(grid, [4, 5])).toEqual([22, 30, 30])
  })
  it('follows the row and column directions of a sagittal image', () => {
    const grid = {origin: [5, 0, 100], direction: [0, 1, 0, 0, 0, -1, -1, 0, 0], spacing: [0.5, 2, 1]}
    expect(pixelToWorld(grid, [10, 3])).toEqual([5, 5, 94])
  })
  it('draws closed outlines and labels them at the top as displayed', () => {
    const square: Point2[] = [[1, 9], [5, 9], [5, 2], [1, 3]]
    expect(toPath([square])).toBe('M1.0 9.0L5.0 9.0L5.0 2.0L1.0 3.0Z')
    expect(anchor([square])).toEqual([5, 2])
    expect(anchor([square.map(([x, y]): Point2 => [x, -y])])).toEqual([1, -9])
  })
})
