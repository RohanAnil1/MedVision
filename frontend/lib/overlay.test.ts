import { describe, expect, it } from 'vitest'
import { bounds, labelPlace, pixelToWorld, toPath, type Box, type Point2 } from './overlay'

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
  it('draws closed outlines', () => {
    const square: Point2[] = [[1, 9], [5, 9], [5, 2], [1, 3]]
    expect(toPath([square])).toBe('M1.0 9.0L5.0 9.0L5.0 2.0L1.0 3.0Z')
    expect(bounds([square, [[-1, 4]]])).toEqual([-1, 2, 5, 9])
  })
  it('puts a label above its mark, below it if that is taken, and otherwise leaves it out', () => {
    const mark: Box = [100, 100, 120, 120], above: Box = [95, 80, 105, 90], below: Box = [130, 125, 140, 135]
    expect(labelPlace(mark, 80, [mark])?.at).toEqual([110, 93])
    expect(labelPlace(mark, 80, [mark, above])?.at).toEqual([110, 138])
    expect(labelPlace(mark, 80, [mark, above, below])).toBeNull()
    expect(labelPlace([100, 2, 120, 20], 80, [[100, 2, 120, 20]])?.at).toEqual([110, 38])  // No room above at the edge of the view.
  })
})
