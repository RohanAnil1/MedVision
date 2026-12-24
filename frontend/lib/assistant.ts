import { create } from 'zustand'
import { json, request, type AIStatus, type ChatEvent, type ReviewJob, type ViewerState } from './api'
import { activeController, applyPreset, goToImage, goToSlice, openSeriesById, setInvert, setLayout, setMode, setProjection, setWindow, type Result } from './commands'
import { reveal, useFindings } from './findings'
import { activeSeries, useViewer, type Layout, type Mode, type Projection } from './store'

export type ReviewKind = 'second-look' | 'quick' | 'deep'
/** `pictures` only asks for permission, for when the copilot wants to look at the screen. */
export interface PreviewRequest { kind: ReviewKind | 'pictures'; findings?: string[] }
export interface ChatMessage { id: number; role: 'user' | 'assistant'; text: string; actions: {text: string; ok: boolean}[]; error?: string }
interface State {
  status: AIStatus | null; load: () => Promise<void>; setStatus: (status: AIStatus) => void
  preview: PreviewRequest | null; openPreview: (preview: PreviewRequest | null) => void
  review: ReviewJob | null; reviewSeries: string; reviewError: string
  startReview: (seriesUID: string, kind: ReviewKind, findings?: string[]) => Promise<void>; cancelReview: () => Promise<void>
  messages: ChatMessage[]; busy: boolean; waiting: number
  send: (text: string) => Promise<void>; stop: () => Promise<void>; clear: () => void
}
export const post = (value: unknown, method = 'POST'): RequestInit => ({method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value)})
const words = (error: unknown) => error instanceof Error ? error.message : String(error)

export function viewerState(): ViewerState {
  const viewer = useViewer.getState(), series = activeSeries(viewer), controller = activeController()
  const base = {mode: viewer.mode, projection: viewer.projection, level: viewer.center, width: viewer.width, inverted: viewer.invert, viewports: viewer.layout}
  if (!series) return base
  const image = controller?.image?.(controller.index())
  const counted = controller && controller.mode !== 'volume' && controller.mode !== 'oblique'
  return {...base, series_uid: series.series_uid, instance_id: image?.instanceId ?? null, frame: image?.frame ?? null,
    slice: counted ? controller.index() + 1 : null, slices: counted ? controller.count : null}
}

/** Actions the copilot may ask for. Each returns what the viewer says really happened. */
const failed = (message: string): Result => ({ok: false, message})
const actions: Record<string, (args: Record<string, unknown>) => Result | Promise<Result>> = {
  set_window: ({preset, level, width}) => typeof preset === 'string' ? applyPreset(preset) : setWindow(Number(level ?? useViewer.getState().center), Number(width ?? useViewer.getState().width)),
  set_view: async ({view, projection}) => {
    const result = await setMode(view as Mode)
    return result.ok && projection && projection !== useViewer.getState().projection ? setProjection(projection as Projection) : result
  },
  go_to_slice: ({number}) => goToSlice(Number(number)),
  show_finding: async ({finding_id}) => {
    const state = useFindings.getState(), {findings, set} = state, finding = findings.find(item => item.id === finding_id)
    if (!finding) return failed('That finding is not in the panel.')
    set({selected: finding.id, marks: true, ...reveal(finding, state)})
    const result = await goToImage(finding.series_uid, finding.instance_id, finding.frame)
    return result.ok ? {ok: true, message: `Showing ${finding.label.toLowerCase()}. ${result.message}`} : result
  },
  set_display: ({invert, viewports}) => {
    const results = [...(typeof invert === 'boolean' ? [setInvert(invert)] : []), ...(viewports ? [setLayout(viewports as Layout)] : [])]
    return results.find(item => !item.ok) ?? (results.length ? {ok: true, message: results.map(item => item.message).join(' ')} : failed('Nothing to change was given.'))
  },
  open_series: ({series_uid}) => openSeriesById(String(series_uid)),
  run_detection: () => {
    const {options, detect, job} = useFindings.getState()
    if (job?.status === 'running' || job?.status === 'queued') return failed('Detection is already running.')
    if (!options?.available) return failed(options?.reason ?? 'Open a series first.')
    void detect(null)
    return {ok: true, message: 'Detection started. With an NVIDIA GPU it usually takes about a minute, otherwise much longer; results appear in the findings panel.'}
  },
}
export async function perform(name: string, args: Record<string, unknown>): Promise<Result> {
  if (!Object.hasOwn(actions, name)) return failed('The viewer does not know this action.')
  try { return await actions[name](args) } catch (error) { return failed(words(error)) }
}

const looking: Record<string, string> = {get_findings: 'Read the findings', list_series: 'Listed the series', get_measurements: 'Read the saved measurements', look_at_image: 'Asked the vision model about this image'}
let conversation = crypto.randomUUID() as string
let nextId = 1

export const useAssistant = create<State>((set, get) => {
  const change = (update: (message: ChatMessage) => Partial<ChatMessage>) =>
    set(state => ({messages: state.messages.map((item, i) => i === state.messages.length - 1 ? {...item, ...update(item)} : item)}))
  return {
    status: null, setStatus: status => set({status}),
    load: async () => { try { set({status: await json<AIStatus>('/ai/status')}) } catch { /* Settings shows the problem. */ } },
    preview: null, openPreview: preview => set({preview}),
    review: null, reviewSeries: '', reviewError: '',
    startReview: async (seriesUID, kind, findings) => {
      set({reviewError: '', reviewSeries: seriesUID})
      try {
        let job = await json<ReviewJob>(`/series/${seriesUID}/ai/reviews`, post({kind, findings: findings ?? null}))
        set({review: job})
        while (job.status === 'queued' || job.status === 'running') {
          await new Promise(resolve => setTimeout(resolve, 600))
          const next = await json<ReviewJob>(`/ai/reviews/${job.id}`)
          const advanced = next.progress !== job.progress
          job = next
          set({review: job})
          if (advanced) void useFindings.getState().load(useFindings.getState().seriesUID)
        }
        if (job.status === 'failed') set({reviewError: job.error || 'The review stopped.'})
      } catch (error) { set({reviewError: words(error), review: null}) }
      await useFindings.getState().load(useFindings.getState().seriesUID)
    },
    cancelReview: async () => { const job = get().review; if (job) await json(`/ai/reviews/${job.id}/cancel`, {method: 'POST'}) },
    messages: [], busy: false, waiting: 0,
    send: async text => {
      if (get().busy || !text.trim()) return
      set(state => ({busy: true, waiting: 0, messages: [...state.messages, {id: nextId++, role: 'user', text: text.trim(), actions: []}, {id: nextId++, role: 'assistant', text: '', actions: []}]}))
      try {
        await request('/ai/chat', post({conversation, message: text.trim(), view: viewerState()}))
        // Short complete responses instead of one open stream: virus scanners may hold an open one back.
        for (let answering = true; answering;) {
          for (const event of await json<ChatEvent[]>(`/ai/chat/${conversation}/events`)) {
            if (event.type === 'done') answering = false
            else await handle(event)
          }
        }
      } catch (error) { change(() => ({error: words(error)})) } finally { set({busy: false, waiting: 0}) }
      async function handle(event: ChatEvent) {
        set({waiting: event.type === 'waiting' ? event.seconds! : 0})
        if (event.type === 'text') change(item => ({text: item.text + event.text}))
        if (event.type === 'look') change(item => ({actions: [...item.actions, {text: looking[event.name!] ?? event.name!, ok: true}]}))
        if (event.type === 'permission') set({preview: {kind: 'pictures'}})
        if (event.type === 'error') change(() => ({error: event.message ?? 'The copilot stopped.'}))
        if (event.type === 'tool') {
          const result = await perform(event.name!, event.arguments ?? {})
          change(item => ({actions: [...item.actions, {text: result.message, ok: result.ok}]}))
          await request(`/ai/chat/${conversation}/results`, post({call_id: event.id, ok: result.ok, message: result.message.slice(0, 1000), view: viewerState()}))
        }
      }
    },
    stop: async () => { try { await request(`/ai/chat/${conversation}/stop`, {method: 'POST'}) } catch { /* Already finished. */ } },
    clear: () => { conversation = crypto.randomUUID(); set({messages: []}) },
  }
})
