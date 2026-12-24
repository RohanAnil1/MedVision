/**
 * Every way of driving the viewer (toolbar, palette, keyboard and copilot) goes through here.
 * Each command checks its input and reports what really happened, so a caller can never claim
 * an action that did not take effect.
 */
import { json, type Instance, type Series, type Study } from './api'
import { activeSeries, toolAvailable, useViewer, type Layout, type Mode, type Projection, type Tool } from './store'

export interface Result { ok: boolean; message: string }
const done = (message: string): Result => ({ok: true, message})
const failed = (message: string): Result => ({ok: false, message})

export const WINDOW_PRESETS = {
  'soft tissue': {label: 'Soft tissue', center: 40, width: 400},
  lung: {label: 'Lung', center: -600, width: 1500},
  bone: {label: 'Bone', center: 400, width: 1800},
  brain: {label: 'Brain', center: 40, width: 80},
} as const
export type WindowPreset = keyof typeof WINDOW_PRESETS
export const MODES: {id: Mode; label: string}[] = [
  {id: 'stack', label: '2D stack'}, {id: 'axial', label: 'Axial'}, {id: 'coronal', label: 'Coronal'},
  {id: 'sagittal', label: 'Sagittal'}, {id: 'oblique', label: 'Oblique'}, {id: 'volume', label: '3D volume'},
]
export const PROJECTIONS: {id: Projection; label: string}[] = [{id: 'slice', label: 'Slice'}, {id: 'mip', label: 'MIP'}, {id: 'minip', label: 'MinIP'}, {id: 'aip', label: 'AIP'}]
export const TOOLS: {id: Tool; label: string; key: string}[] = [
  {id: 'WindowLevel', label: 'Window / level', key: 'W'}, {id: 'Pan', label: 'Pan', key: 'P'}, {id: 'Zoom', label: 'Zoom', key: 'Z'},
  {id: 'Length', label: 'Length', key: 'L'}, {id: 'Angle', label: 'Angle', key: 'A'}, {id: 'CobbAngle', label: 'Cobb angle', key: 'C'},
  {id: 'RectangleROI', label: 'Rectangle ROI', key: 'R'}, {id: 'EllipticalROI', label: 'Ellipse ROI', key: 'E'}, {id: 'PlanarFreehandROI', label: 'Freehand ROI', key: 'F'},
]

/** What a mounted viewport can do. Viewports register themselves by slot. */
export interface ViewportController {
  seriesUID: string; mode: Mode; count: number; index: () => number
  goTo: (index: number) => Promise<void>
  image?: (index: number) => {instanceId: string; frame: number} | undefined
  indexOf?: (instanceId: string, frame: number) => number
  toggleCine?: () => void
}
const controllers = new Map<number, ViewportController>()
const listeners = new Set<() => void>()
export function registerViewport(slot: number, controller: ViewportController) {
  controllers.set(slot, controller)
  listeners.forEach(listener => listener())
  return () => { if (controllers.get(slot) === controller) controllers.delete(slot) }
}
export const activeController = () => controllers.get(useViewer.getState().active)

/** Wait for the active viewport to finish loading the requested view. */
function whenReady(seriesUID: string, mode: Mode, timeout = 45000) {
  return new Promise<ViewportController | undefined>(resolve => {
    const check = () => {
      const controller = activeController()
      if (controller?.seriesUID === seriesUID && controller.mode === mode) finish(controller)
    }
    const finish = (controller?: ViewportController) => { listeners.delete(check); clearTimeout(timer); resolve(controller) }
    const timer = setTimeout(finish, timeout)
    listeners.add(check)
    check()
  })
}

export function setWindow(center: number, width: number): Result {
  if (!Number.isFinite(center) || !Number.isFinite(width) || width < 1) return failed('The window width must be at least 1.')
  useViewer.getState().setWindow(center, width)
  return done(`Window set to level ${center}, width ${width}.`)
}
export function applyPreset(name: string): Result {
  const key = name.toLowerCase()
  if (!Object.hasOwn(WINDOW_PRESETS, key)) return failed(`Unknown window preset. Choose one of: ${Object.keys(WINDOW_PRESETS).join(', ')}.`)
  const preset = WINDOW_PRESETS[key as WindowPreset]
  setWindow(preset.center, preset.width)
  return done(`${preset.label} window applied (level ${preset.center}, width ${preset.width}).`)
}
export function setInvert(invert: boolean): Result { useViewer.getState().setInvert(invert); return done(invert ? 'Greyscale inverted.' : 'Greyscale back to normal.') }
export function setTool(tool: Tool): Result {
  const {mode, cpu} = useViewer.getState()
  const label = TOOLS.find(item => item.id === tool)?.label
  if (!label) return failed('Unknown tool.')
  if (!toolAvailable(tool, mode, cpu)) return failed(`${label} is not available in this view.`)
  useViewer.getState().setTool(tool)
  return done(`${label} selected.`)
}
export function setLayout(layout: Layout): Result {
  if (layout !== 1 && layout !== 4) return failed('The layout can show 1 or 4 viewports.')
  useViewer.getState().setLayout(layout)
  return done(layout === 1 ? 'Showing one viewport.' : 'Showing four viewports.')
}
export async function setMode(mode: Mode): Promise<Result> {
  const label = MODES.find(item => item.id === mode)?.label
  if (!label) return failed('Unknown view.')
  const series = activeSeries(useViewer.getState())
  useViewer.getState().setMode(mode)
  if (!series) return done(`${label} view selected. Open a series to see it.`)
  return await whenReady(series.series_uid, mode) ? done(`${label} view is showing.`) : failed(`The ${label} view could not be shown for this series.`)
}
export function setProjection(projection: Projection): Result {
  if (!PROJECTIONS.some(item => item.id === projection)) return failed('Unknown projection.')
  if (!['axial', 'coronal', 'sagittal'].includes(useViewer.getState().mode)) return failed('Projections need the axial, coronal or sagittal view.')
  useViewer.getState().setProjection(projection)
  return done(projection === 'slice' ? 'Showing single slices.' : `Showing the ${projection.toUpperCase()} projection.`)
}
/** `number` counts from 1, as shown on screen. */
export async function goToSlice(number: number): Promise<Result> {
  const controller = activeController()
  if (!controller) return failed('Open a series first.')
  if (controller.mode === 'volume' || controller.mode === 'oblique') return failed('This view has no slices to step through.')
  if (!Number.isInteger(number) || number < 1 || number > controller.count) return failed(`This view has slices 1 to ${controller.count}.`)
  await controller.goTo(number - 1)
  return done(`Showing slice ${number} of ${controller.count}.`)
}
export async function stepSlice(delta: number): Promise<Result> {
  const controller = activeController()
  if (!controller) return failed('Open a series first.')
  return goToSlice(Math.max(1, Math.min(controller.count, controller.index() + 1 + delta)))
}
/** Show one acquired image in the 2D stack, switching view if needed. */
export async function goToImage(seriesUID: string, instanceId: string, frame: number): Promise<Result> {
  const viewer = useViewer.getState()
  if (activeSeries(viewer)?.series_uid !== seriesUID) return failed('That finding belongs to a series that is not open.')
  if (viewer.mode !== 'stack') viewer.setMode('stack')
  const controller = await whenReady(seriesUID, 'stack')
  const index = controller?.indexOf?.(instanceId, frame) ?? -1
  if (!controller || index < 0) return failed('That image could not be shown.')
  await controller.goTo(index)
  return done(`Showing slice ${index + 1} of ${controller.count}.`)
}
export async function openSeries(series: Series): Promise<Result> {
  const viewer = useViewer.getState()
  viewer.openSeries(series)
  // Start from the window the scanner recorded; a CT preset makes most MR images unreadable.
  const [image] = await json<Instance[]>(`/series/${series.series_uid}/instances`)
  const first = (value: string | string[] | null | undefined) => Number(Array.isArray(value) ? value[0] : value ?? NaN)
  const center = first(image?.window_center), width = first(image?.window_width)
  if (Number.isFinite(center) && width >= 1) viewer.setWindow(center, width)
  return done(`Opened ${series.description || 'unnamed series'}.`)
}
export async function openSeriesById(seriesUID: string): Promise<Result> {
  const studies = await json<Study[]>('/studies')
  const series = studies.flatMap(study => study.series).find(item => item.series_uid === seriesUID)
  return series ? openSeries(series) : failed('That series is not in the archive.')
}
export function toggleCine(): Result {
  const controller = activeController()
  if (!controller?.toggleCine) return failed('Cine needs a 2D stack.')
  controller.toggleCine()
  return done('Cine toggled.')
}
