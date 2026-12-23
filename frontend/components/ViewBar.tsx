import { Contrast, Grid2X2, Square } from 'lucide-react'
import { Button } from './ui/button'
import { MODES, PROJECTIONS, setInvert, setLayout, setMode, setProjection, WINDOW_PRESETS } from '../lib/commands'
import { useViewer, type Projection } from '../lib/store'

export function ViewBar() {
  const {mode, projection, center, width, invert, cpu, layout, setWindow, setCPU} = useViewer()
  const preset = Object.values(WINDOW_PRESETS).find(item => item.center === center && item.width === width)
  return <div className="view-bar">
    <div className="segmented" role="group" aria-label="View">{MODES.map(item => <Button key={item.id} size="small" variant={mode === item.id ? 'default' : 'ghost'} aria-pressed={mode === item.id} onClick={() => void setMode(item.id)}>{item.label}</Button>)}</div>
    {['axial', 'coronal', 'sagittal'].includes(mode) && <select aria-label="Projection" value={projection} onChange={e => setProjection(e.target.value as Projection)}>{PROJECTIONS.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select>}
    <div className="window-controls">
    <select aria-label="Window preset" value={preset ? `${preset.center},${preset.width}` : ''} onChange={e => { const [c, w] = e.target.value.split(',').map(Number); setWindow(c, w) }}>
      <option value="" disabled>Custom window</option>{Object.values(WINDOW_PRESETS).map(item => <option key={item.label} value={`${item.center},${item.width}`}>{item.label}</option>)}</select>
    <label title="Window width">W <input aria-label="Window width" type="number" min={1} value={width} onChange={e => setWindow(center, Math.max(1, Number(e.target.value)))}/></label>
    <label title="Window level">L <input aria-label="Window level" type="number" value={center} onChange={e => setWindow(Number(e.target.value), width)}/></label>
    <Button size="icon" variant={invert ? 'default' : 'ghost'} aria-label="Invert greyscale" aria-pressed={invert} title="Invert greyscale (I)" onClick={() => setInvert(!invert)}><Contrast size={17}/></Button>
    <label title="Render 2D images without the graphics card"><input type="checkbox" checked={cpu} onChange={e => setCPU(e.target.checked)}/> CPU 2D</label>
    <div className="segmented" role="group" aria-label="Layout">
      <Button size="icon" title="Single viewport (G)" aria-label="Single viewport" aria-pressed={layout === 1} variant={layout === 1 ? 'default' : 'ghost'} onClick={() => setLayout(1)}><Square size={16}/></Button>
      <Button size="icon" title="Four viewports (G)" aria-label="Four viewports" aria-pressed={layout === 4} variant={layout === 4 ? 'default' : 'ghost'} onClick={() => setLayout(4)}><Grid2X2 size={16}/></Button>
    </div>
    </div>
  </div>
}
