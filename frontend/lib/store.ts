import { create } from 'zustand'
import type { Series } from './api'

export type Mode = 'stack' | 'axial' | 'coronal' | 'sagittal' | 'oblique' | 'volume'
export type Projection = 'slice' | 'mip' | 'minip' | 'aip'
export type Tool = 'WindowLevel' | 'Pan' | 'Zoom' | 'Length' | 'Angle' | 'CobbAngle' | 'RectangleROI' | 'EllipticalROI' | 'PlanarFreehandROI' | 'TrackballRotate'
export type Panel = 'findings' | 'copilot' | 'measurements' | 'metadata'
export type Layout = 1 | 4

interface State {
  tool: Tool; center: number; width: number; invert: boolean; cpu: boolean
  setTool: (tool: Tool) => void; setWindow: (center: number, width: number) => void
  setInvert: (invert: boolean) => void; setCPU: (cpu: boolean) => void
  projection: Projection; setProjection: (projection: Projection) => void
  mode: Mode; setMode: (mode: Mode) => void
  layout: Layout; setLayout: (layout: Layout) => void
  active: number; setActive: (active: number) => void
  slots: (Series | null)[]; openSeries: (series: Series) => void
  /** Open panels, most recent last. Closing one returns to the one before it. */
  panels: Panel[]; togglePanel: (panel: Panel) => void; showPanel: (panel: Panel) => void
}

export const useViewer = create<State>(set => ({
  tool: 'WindowLevel', center: 40, width: 400, invert: false, cpu: false,
  setTool: tool => set({tool}), setWindow: (center, width) => set({center, width}),
  setInvert: invert => set({invert}), setCPU: cpu => set({cpu}),
  projection: 'slice', setProjection: projection => set({projection}),
  mode: 'stack', setMode: mode => set({mode}),
  layout: 1, setLayout: layout => set(state => ({layout, active: Math.min(state.active, layout - 1)})),
  active: 0, setActive: active => set({active}),
  slots: [null, null, null, null],
  openSeries: series => set(state => ({slots: state.slots.map((item, i) => i === state.active ? series : item)})),
  panels: [],
  togglePanel: panel => set(state => ({panels: state.panels.at(-1) === panel ? state.panels.slice(0, -1) : [...state.panels.filter(p => p !== panel), panel]})),
  showPanel: panel => set(state => ({panels: [...state.panels.filter(p => p !== panel), panel]})),
}))

export const activeSeries = (state: State) => state.slots[state.active]
/** CPU rendering has no GPU viewport for reconstructed planes; those go through the local service. */
export const usesReconstruction = (mode: Mode, cpu: boolean) => mode === 'oblique' || (cpu && ['axial', 'coronal', 'sagittal'].includes(mode))
export const toolAvailable = (tool: Tool, mode: Mode, cpu: boolean) =>
  mode === 'volume' ? ['Pan', 'Zoom'].includes(tool) : !usesReconstruction(mode, cpu)
