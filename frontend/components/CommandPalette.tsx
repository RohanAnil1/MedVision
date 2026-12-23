import { useEffect, useMemo, useRef, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import type { Study } from '../lib/api'
import { activeController, applyPreset, goToImage, goToSlice, MODES, openSeries, setInvert, setLayout, setMode, setProjection, setTool, toggleCine, TOOLS, PROJECTIONS, WINDOW_PRESETS, type Result } from '../lib/commands'
import { useFindings, visible } from '../lib/findings'
import { useViewer } from '../lib/store'

interface Item { id: string; group: string; label: string; hint?: string; run: () => Result | Promise<Result> | void }
interface Props { studies: Study[]; onClose: () => void; onSettings: () => void; onImport: () => void }

export function CommandPalette({studies, onClose, onSettings, onImport}: Props) {
  const [query, setQuery] = useState(''), [index, setIndex] = useState(0), [message, setMessage] = useState('')
  const list = useRef<HTMLDivElement>(null)
  const items = useMemo<Item[]>(() => {
    const viewer = useViewer.getState(), findings = useFindings.getState()
    const slice = Number(query.replace(/^(go to )?slice\s*/i, '').trim())
    const count = activeController()?.count
    const all: Item[] = [
      ...findings.findings.filter(finding => finding.status !== 'rejected' && visible(finding, findings)).map(finding => ({id: finding.id, group: 'Findings', label: `${finding.label}${finding.location ? `, ${finding.location}` : ''}`, hint: finding.measurements.longest_mm ? `${finding.measurements.longest_mm.toFixed(1)} mm` : undefined, run: () => { findings.set({selected: finding.id}); viewer.showPanel('findings'); return goToImage(finding.series_uid, finding.instance_id, finding.frame) }})),
      {id: 'detect', group: 'Findings', label: 'Run detection', run: () => { viewer.showPanel('findings'); void findings.detect(null) }},
      ...Object.entries(WINDOW_PRESETS).map(([name, preset], i) => ({id: `window-${name}`, group: 'Window', label: `${preset.label} window`, hint: String(i + 1), run: () => applyPreset(name)})),
      {id: 'invert', group: 'Window', label: 'Invert greyscale', hint: 'I', run: () => setInvert(!viewer.invert)},
      ...MODES.map(mode => ({id: `mode-${mode.id}`, group: 'View', label: `${mode.label} view`, run: () => setMode(mode.id)})),
      ...PROJECTIONS.map(item => ({id: `projection-${item.id}`, group: 'View', label: `${item.label} projection`, run: () => setProjection(item.id)})),
      {id: 'layout-1', group: 'View', label: 'Single viewport', hint: 'G', run: () => setLayout(1)}, {id: 'layout-4', group: 'View', label: 'Four viewports', hint: 'G', run: () => setLayout(4)},
      {id: 'cine', group: 'View', label: 'Play or pause cine', hint: 'Space', run: toggleCine},
      ...TOOLS.map(tool => ({id: `tool-${tool.id}`, group: 'Tools', label: tool.label, hint: tool.key, run: () => setTool(tool.id)})),
      {id: 'import', group: 'Application', label: 'Import a DICOM folder', run: onImport}, {id: 'settings', group: 'Application', label: 'Open settings', run: onSettings},
      ...studies.flatMap(study => study.series.map(series => ({id: series.series_uid, group: 'Series', label: series.description || 'Unnamed series', hint: `${series.modality}, ${study.patient_name.replaceAll('^', ' ').trim() || 'unnamed patient'}`, run: () => openSeries(series)}))),
    ]
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    const matching = all.filter(item => words.every(word => `${item.group} ${item.label} ${item.hint ?? ''}`.toLowerCase().includes(word)))
    if (query.trim() && Number.isInteger(slice) && count) matching.unshift({id: 'slice', group: 'Go to', label: `Slice ${slice} of ${count}`, run: () => goToSlice(slice)})
    return matching.slice(0, 60)
  }, [query, studies])
  useEffect(() => { setIndex(0); setMessage('') }, [query])
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({block: 'nearest'}) }, [index])
  async function run(item?: Item) {
    if (!item) return
    const outcome = item.run()
    // Views can take a while to load; close straight away and only stay open for an immediate refusal.
    if (outcome && !(outcome instanceof Promise) && !outcome.ok) { setMessage(outcome.message); return }
    onClose()
    if (outcome instanceof Promise) { const result = await outcome.catch(error => ({ok: false, message: String(error)})); if (!result.ok) useFindings.getState().set({error: result.message}) }
  }
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose() }}><Dialog.Portal><Dialog.Overlay className="palette-overlay"/>
    <Dialog.Content className="palette" aria-describedby={undefined} onCloseAutoFocus={event => event.preventDefault()}>
      <Dialog.Title className="sr-only">Command palette</Dialog.Title>
      <input autoFocus role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={items[index] ? `palette-${index}` : undefined} aria-label="Search studies or run a command" placeholder="Try “lung”, “coronal” or a slice number" value={query} onChange={e => setQuery(e.target.value)}
        onKeyDown={event => {
          if (event.key === 'ArrowDown') { event.preventDefault(); setIndex(Math.min(items.length - 1, index + 1)) }
          if (event.key === 'ArrowUp') { event.preventDefault(); setIndex(Math.max(0, index - 1)) }
          if (event.key === 'Enter') { event.preventDefault(); void run(items[index]) }
        }}/>
      {message && <p className="palette-message" role="alert">{message}</p>}
      <div className="palette-list" id="palette-list" role="listbox" aria-label="Commands" ref={list}>{items.map((item, i) => <div key={item.id}>
        {items[i - 1]?.group !== item.group && <div className="palette-group" aria-hidden="true">{item.group}</div>}
        <div id={`palette-${i}`} role="option" aria-selected={i === index} className="palette-item" onPointerMove={() => setIndex(i)} onClick={() => void run(item)}><span>{item.label}</span>{item.hint && <span className="palette-hint">{item.hint}</span>}</div>
      </div>)}{!items.length && <p className="palette-empty">Nothing matches “{query}”.</p>}</div>
    </Dialog.Content></Dialog.Portal></Dialog.Root>
}
