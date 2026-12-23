import { applyPreset, setInvert, setLayout, setTool, stepSlice, toggleCine, TOOLS, WINDOW_PRESETS, type WindowPreset } from './commands'
import { useViewer } from './store'

const presets = Object.keys(WINDOW_PRESETS) as WindowPreset[]
/** Single-key shortcuts, ignored while typing or when a dialog is open. */
export function handleShortcut(event: KeyboardEvent, openPalette: () => void) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); openPalette(); return }
  const target = event.target as HTMLElement | null
  if (event.ctrlKey || event.metaKey || event.altKey || target?.closest('input, select, textarea, [contenteditable], [role=dialog]')) return
  const key = event.key
  const steps: Record<string, number> = {ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10, Home: -Infinity, End: Infinity}
  const tool = TOOLS.find(item => item.key === key.toUpperCase())
  if (key in steps) void stepSlice(steps[key])
  else if (key === ' ' && !target?.closest('button, [role=tab], [role=option]')) toggleCine()
  else if (tool) setTool(tool.id)
  else if (key.toUpperCase() === 'I') setInvert(!useViewer.getState().invert)
  else if (key.toUpperCase() === 'G') setLayout(useViewer.getState().layout === 1 ? 4 : 1)
  else if (Number(key) >= 1 && Number(key) <= presets.length) applyPreset(presets[Number(key) - 1])
  else return
  event.preventDefault()
}
