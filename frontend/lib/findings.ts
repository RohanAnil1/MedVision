import { create } from 'zustand'
import { json, type DetectionJob, type DetectionOptions, type Finding, type FindingsResponse } from './api'
import { notifyMeasurements } from './annotations'

export type Sensitivity = 'high' | 'balanced' | 'strict'
const strictness: Sensitivity[] = ['high', 'balanced', 'strict']
export type Outlines = Record<string, Record<string, [number, number][][]>>
interface State {
  seriesUID: string; run: FindingsResponse['run']; findings: Finding[]; outlines: Outlines
  options: DetectionOptions | null; job: DetectionJob | null; error: string
  sensitivity: Sensitivity; minimumSize: number; showRejected: boolean; marks: boolean; selected: string
  set: (values: Partial<Pick<State, 'sensitivity' | 'minimumSize' | 'showRejected' | 'marks' | 'selected' | 'error'>>) => void
  load: (seriesUID: string) => Promise<void>
  detect: (detectors: string[] | null) => Promise<void>
  cancel: () => Promise<void>
  update: (id: string, changes: {status?: Finding['status']; label?: string; note?: string}) => Promise<void>
}
const body = (value: unknown, method = 'POST'): RequestInit => ({method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value)})
const message = (error: unknown) => error instanceof Error ? error.message : String(error)
export const running = (job: DetectionJob | null) => job?.status === 'queued' || job?.status === 'running'

export const useFindings = create<State>((set, get) => ({
  seriesUID: '', run: null, findings: [], outlines: {}, options: null, job: null, error: '',
  sensitivity: 'balanced', minimumSize: 0, showRejected: false, marks: true, selected: '',
  set: values => set(values),
  load: async seriesUID => {
    const changed = get().seriesUID !== seriesUID
    if (changed) set({seriesUID, run: null, findings: [], outlines: {}, options: null, error: '', selected: '', job: running(get().job) ? get().job : null})
    if (!seriesUID) return
    try {
      const [response, outlines, options] = await Promise.all([
        json<FindingsResponse>(`/series/${seriesUID}/findings`), json<Outlines>(`/series/${seriesUID}/findings/outlines`),
        json<DetectionOptions>(`/series/${seriesUID}/detectors`)])
      if (get().seriesUID === seriesUID) set({run: response.run, findings: response.findings, outlines, options})
    } catch (error) { if (get().seriesUID === seriesUID) set({error: message(error)}) }
  },
  detect: async detectors => {
    const seriesUID = get().seriesUID
    set({error: ''})
    try {
      let job = await json<DetectionJob>(`/series/${seriesUID}/detections`, body({detectors}))
      set({job})
      while (running(job)) {
        await new Promise(resolve => setTimeout(resolve, 500))
        job = await json<DetectionJob>(`/detections/${job.id}`)
        set({job})
      }
      if (job.status === 'failed') set({error: job.error || 'Detection failed.'})
      await get().load(get().seriesUID)
    } catch (error) { set({error: message(error), job: null}) }
  },
  cancel: async () => { const job = get().job; if (job) await json(`/detections/${job.id}/cancel`, {method: 'POST'}) },
  update: async (id, changes) => {
    try {
      const updated = await json<Finding>(`/findings/${id}`, body(changes, 'PUT'))
      set(state => ({findings: state.findings.map(item => item.id === id ? updated : item), error: ''}))
      notifyMeasurements()
    } catch (error) { set({error: message(error)}) }
  },
}))

/** Whether a finding passes the current filters. Reviewed findings are always kept in view. */
export function visible(finding: Finding, state: Pick<State, 'sensitivity' | 'minimumSize' | 'showRejected'>) {
  if (finding.status === 'rejected') return state.showRejected
  if (finding.status === 'accepted') return true
  if ((finding.measurements.longest_mm ?? Infinity) < state.minimumSize) return false
  // The server states the strictest setting that still shows a finding. Groq's observations have none.
  return !finding.level || strictness.indexOf(finding.level) >= strictness.indexOf(state.sensitivity)
}
/** The changes to the filters that bring a hidden finding into view, and no others. */
export function reveal(finding: Finding, state: Pick<State, 'sensitivity' | 'minimumSize' | 'showRejected'>): Partial<Pick<State, 'sensitivity' | 'minimumSize' | 'showRejected'>> {
  if (visible(finding, state)) return {}
  if (finding.status === 'rejected') return {showRejected: true}
  const looser = finding.level && strictness.indexOf(finding.level) < strictness.indexOf(state.sensitivity)
  return {minimumSize: 0, ...(looser && {sensitivity: finding.level!})}
}
export const fromGroq = (finding: Finding) => finding.sources.every(source => source.detector === 'groq-review')
export const confidence = (finding: Finding) => fromGroq(finding) ? 'low reliability' : finding.sources.length > 1 ? 'two models' : 'one model'
