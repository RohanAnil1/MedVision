import { useEffect, useState, type RefObject } from 'react'
import { core } from '../lib/cornerstone'
import { useFindings, visible } from '../lib/findings'
import { anchor, pixelToWorld, toPath, type Point2 } from '../lib/overlay'
import { useViewer } from '../lib/store'

/** Draws findings of the displayed image. Shapes are projected through the camera, so zoom, rotation and flips keep them in place. */
export function FindingOverlay({element, viewport, imageKey, seriesUID}: {element: RefObject<HTMLDivElement>; viewport: () => core.StackViewport | undefined; imageKey: string; seriesUID: string}) {
  const [, redraw] = useState(0)
  const state = useFindings()
  useEffect(() => {
    const target = element.current
    if (!target) return
    let pending = 0
    const update = () => { cancelAnimationFrame(pending); pending = requestAnimationFrame(() => redraw(n => n + 1)) }
    const events = [core.Enums.Events.IMAGE_RENDERED, core.Enums.Events.CAMERA_MODIFIED, core.Enums.Events.CAMERA_RESET]
    for (const event of events) target.addEventListener(event, update)
    return () => { cancelAnimationFrame(pending); for (const event of events) target.removeEventListener(event, update) }
  }, [])
  const current = viewport()
  if (!state.marks || state.seriesUID !== seriesUID || !current) return null
  const grid = current.getImageData()
  if (!grid) return null
  // The CPU renderer counts from the corner of the first pixel, the GPU renderer from its centre.
  const shift = core.getShouldUseCPURendering() ? 0.5 : 0
  const shapes = state.findings.filter(finding => finding.status !== 'rejected' && visible(finding, state)).flatMap(finding => {
    const pixels = state.outlines[finding.id]?.[imageKey]
    if (!pixels?.length) return []
    return [{finding, polygons: pixels.map(polygon => polygon.map(([column, row]) => current.worldToCanvas(pixelToWorld(grid, [column + shift, row + shift])) as Point2))}]
  })
  // Labels must stay readable, so one that would cover another is left out. The selected finding is placed first.
  const placed: [number, number, number][] = [], labels = new Map<string, Point2>()
  for (const {finding, polygons} of [...shapes].sort((a, b) => Number(b.finding.id === state.selected) - Number(a.finding.id === state.selected))) {
    const [x, top] = anchor(polygons), y = Math.max(14, top - 7), width = finding.label.length * 7.4
    if (placed.some(other => Math.abs(other[0] - x) < (other[2] + width) / 2 && Math.abs(other[1] - y) < 16)) continue
    placed.push([x, y, width]); labels.set(finding.id, [x, y])
  }
  return <svg className="finding-overlay" aria-hidden="true">{shapes.map(({finding, polygons}) => {
    const label = labels.get(finding.id)
    const selected = state.selected === finding.id
    return <g key={finding.id} className={`finding-mark ${finding.status} shape-${finding.shape} ${selected ? 'selected' : ''}`}>
      <path className="halo" d={toPath(polygons)}/><path d={toPath(polygons)} onPointerDown={event => { event.stopPropagation(); state.set({selected: finding.id}); useViewer.getState().showPanel('findings') }}/>
      {label && <text x={label[0]} y={label[1]}>{finding.label}</text>}
    </g>
  })}</svg>
}
