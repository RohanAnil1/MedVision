import { beforeEach, describe, expect, it, vi } from 'vitest'
vi.mock('./annotations', () => ({notifyMeasurements: () => undefined}))
import type { Finding, Series } from './api'
import { perform } from './assistant'
import { applyPreset, goToImage, goToSlice, registerViewport, setMode, setProjection, setTool, setWindow } from './commands'
import { reveal, useFindings, visible } from './findings'
import { useViewer } from './store'

const series = {series_uid: '1.2.3', description: 'Chest', modality: 'CT'} as Series
let shown = 0
function mount(mode: 'stack' | 'axial', count = 10) {
  shown = 0
  return registerViewport(0, {seriesUID: '1.2.3', mode, count, index: () => shown, goTo: async index => { shown = index },
    ...(mode === 'stack' && {indexOf: (id: string, frame: number) => id === 'image-7' && frame === 0 ? 6 : -1})})
}
beforeEach(() => { const viewer = useViewer.getState(); viewer.openSeries(series); viewer.setMode('stack'); viewer.setWindow(40, 400) })

describe('viewer commands', () => {
  it('reports what happened and refuses what cannot be done', async () => {
    const unmount = mount('stack')
    expect(await goToSlice(4)).toEqual({ok: true, message: 'Showing slice 4 of 10.'})
    expect(shown).toBe(3)
    for (const number of [0, 11, 2.5, NaN]) expect((await goToSlice(number)).ok).toBe(false)
    expect(shown).toBe(3)
    expect(applyPreset('Lung').ok).toBe(true)
    expect([useViewer.getState().center, useViewer.getState().width]).toEqual([-600, 1500])
    expect(applyPreset('constructor').ok).toBe(false)
    expect(setWindow(NaN, 100).ok).toBe(false); expect(setWindow(0, 0).ok).toBe(false)
    expect([useViewer.getState().center, useViewer.getState().width]).toEqual([-600, 1500])
    expect(setProjection('mip').ok).toBe(false)
    expect(setTool('Nothing' as never).ok).toBe(false)
    unmount()
  })
  it('only claims a view once it is really showing', async () => {
    vi.useFakeTimers()
    const pending = setMode('coronal')
    await vi.advanceTimersByTimeAsync(46000)
    expect(await pending).toEqual({ok: false, message: 'The Coronal view could not be shown for this series.'})
    vi.useRealTimers()
  })
  it('jumps from a finding to its image, and not into another series', async () => {
    const unmount = mount('stack')
    expect(await goToImage('1.2.3', 'image-7', 0)).toEqual({ok: true, message: 'Showing slice 7 of 10.'})
    expect((await goToImage('1.2.3', 'missing', 0)).ok).toBe(false)
    expect((await goToImage('9.9.9', 'image-7', 0)).ok).toBe(false)
    unmount()
  })
})

describe('copilot actions', () => {
  it('runs only known actions with real results', async () => {
    const unmount = mount('stack')
    expect(await perform('go_to_slice', {number: 2})).toEqual({ok: true, message: 'Showing slice 2 of 10.'})
    for (const name of ['constructor', 'delete_study', 'accept_finding', '__proto__']) expect((await perform(name, {})).ok).toBe(false)
    expect((await perform('show_finding', {finding_id: 'nope'})).ok).toBe(false)
    expect((await perform('set_display', {})).ok).toBe(false)
    unmount()
  })
})

describe('finding filters', () => {
  const finding = (level: Finding['level'], longest: number | null, extra: object = {}) => ({status: 'proposed', shape: 'outline', measurements: {longest_mm: longest}, sources: [], level, ...extra}) as unknown as Finding
  const state: Parameters<typeof visible>[1] = {sensitivity: 'balanced', minimumSize: 6, showRejected: false}
  it('filters on size and sensitivity but never hides what it cannot judge', () => {
    expect(visible(finding('balanced', 8), state)).toBe(true)
    expect(visible(finding('strict', 8), state)).toBe(true)
    expect(visible(finding('high', 8), state)).toBe(false)
    expect(visible(finding('high', 8), {...state, sensitivity: 'high'})).toBe(true)
    expect(visible(finding('balanced', 8), {...state, sensitivity: 'strict'})).toBe(false)
    expect(visible(finding('strict', 4), state)).toBe(false)
    expect(visible(finding(null, 8), state)).toBe(true)
    expect(visible(finding(null, null), state)).toBe(true)
  })
  it('keeps accepted findings and hides rejected ones unless asked', () => {
    expect(visible(finding('high', 1, {status: 'accepted'}), state)).toBe(true)
    expect(visible(finding('strict', 20, {status: 'rejected'}), state)).toBe(false)
    expect(visible(finding('strict', 20, {status: 'rejected'}), {...state, showRejected: true})).toBe(true)
  })
  it('reveals a hidden finding by changing only what hides it', () => {
    const strict = {...state, sensitivity: 'strict' as const}
    expect(reveal(finding('strict', 8), state)).toEqual({})
    expect(reveal(finding('strict', 4), strict)).toEqual({minimumSize: 0})
    expect(reveal(finding('high', 8), strict)).toEqual({minimumSize: 0, sensitivity: 'high'})
    expect(reveal(finding('strict', 8, {status: 'rejected'}), state)).toEqual({showRejected: true})
    for (const hidden of [finding('high', 1), finding('high', 8, {status: 'rejected'})]) expect(visible(hidden, {...state, ...reveal(hidden, state)})).toBe(true)
  })
  it('starts empty for every series', () => { expect(useFindings.getState().findings).toEqual([]) })
})
