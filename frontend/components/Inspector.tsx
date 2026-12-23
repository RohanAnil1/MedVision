import { Info, MessageSquareText, Ruler, ScanSearch, X } from 'lucide-react'
import { Button } from './ui/button'
import { Copilot } from './Copilot'
import { Findings } from './Findings'
import { Measurements } from './Measurements'
import { useFindings, visible } from '../lib/findings'
import { activeSeries, useViewer, type Panel } from '../lib/store'

const PANELS: {id: Panel; label: string; short: string; icon: typeof Info}[] = [
  {id: 'findings', label: 'Findings', short: 'Findings', icon: ScanSearch},
  {id: 'copilot', label: 'Copilot', short: 'Copilot', icon: MessageSquareText},
  {id: 'measurements', label: 'Saved measurements', short: 'Measure', icon: Ruler},
  {id: 'metadata', label: 'Metadata', short: 'Metadata', icon: Info},
]
export function PanelRail() {
  const panels = useViewer(state => state.panels), toggle = useViewer(state => state.togglePanel)
  const open = useFindings(state => state.findings.filter(item => item.status === 'proposed' && visible(item, state)).length)
  return <nav className="panel-rail" aria-label="Panels">{PANELS.map(item => <button type="button" key={item.id} aria-label={item.label} aria-pressed={panels.at(-1) === item.id} title={item.label} onClick={() => toggle(item.id)}>
    <item.icon size={19}/><span>{item.short}</span>{item.id === 'findings' && open > 0 && <em aria-hidden="true">{open}</em>}
  </button>)}</nav>
}

export function Inspector({metadata, onError, onSettings}: {metadata: Record<string, unknown> | null; onError: (message: string) => void; onSettings: () => void}) {
  const panel = useViewer(state => state.panels.at(-1)), toggle = useViewer(state => state.togglePanel)
  const series = useViewer(activeSeries)
  if (!panel) return null
  return <aside className="inspector" aria-label={PANELS.find(item => item.id === panel)?.label}>
    <header><h2>{PANELS.find(item => item.id === panel)?.label}</h2><Button size="icon" variant="ghost" aria-label="Close panel" onClick={() => toggle(panel)}><X size={16}/></Button></header>
    {panel === 'findings' && <Findings onSettings={onSettings}/>}
    {panel === 'copilot' && <Copilot onSettings={onSettings}/>}
    {panel === 'measurements' && (series ? <Measurements seriesUID={series.series_uid} onError={onError}/> : <p className="panel-note">Open a series to see its measurements.</p>)}
    {panel === 'metadata' && <div className="metadata">{metadata
      ? Object.entries(metadata).map(([tag, value]) => <div className="tag" key={tag}><code>{tag}</code><pre>{JSON.stringify(value, null, 2)}</pre></div>)
      : <p className="panel-note">Open a series in the 2D stack to inspect the DICOM tags of the image on screen.</p>}</div>}
  </aside>
}
