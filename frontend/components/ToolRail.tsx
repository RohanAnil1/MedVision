import { Circle, Move, Pentagon, Ruler, ScanLine, Square, Sun, Triangle, ZoomIn, type LucideIcon } from 'lucide-react'
import { Button } from './ui/button'
import { setTool, TOOLS } from '../lib/commands'
import { toolAvailable, useViewer, type Tool } from '../lib/store'

const icons: Partial<Record<Tool, LucideIcon>> = {WindowLevel: Sun, Pan: Move, Zoom: ZoomIn, Length: Ruler, Angle: Triangle, CobbAngle: ScanLine, RectangleROI: Square, EllipticalROI: Circle, PlanarFreehandROI: Pentagon}
export function ToolRail() {
  const tool = useViewer(state => state.tool), mode = useViewer(state => state.mode), cpu = useViewer(state => state.cpu)
  return <div className="tool-rail" role="toolbar" aria-label="Image tools" aria-orientation="vertical">
    {TOOLS.map((item, i) => {
      const Icon = icons[item.id]!, available = toolAvailable(item.id, mode, cpu)
      const reason = mode === 'volume' ? 'Drag to rotate; use the volume display controls' : 'Use the window fields and reconstruction controls'
      return <span key={item.id} className={i === 3 ? 'rail-group' : undefined}><Button size="icon" title={available ? `${item.label} (${item.key})` : reason} aria-label={item.label} aria-pressed={available && tool === item.id}
        disabled={!available} variant={available && tool === item.id ? 'default' : 'ghost'} onClick={() => setTool(item.id)}><Icon size={18}/></Button></span>
    })}
  </div>
}
