import { FolderOpen } from 'lucide-react'
import { Button } from './ui/button'
import { Reconstruction } from './Reconstruction'
import { Viewport } from './Viewport'
import { useViewer, usesReconstruction } from '../lib/store'

export function ViewportGrid({connected, onImport, onMetadata}: {connected: boolean; onImport: () => void; onMetadata: (id: string) => void}) {
  const slots = useViewer(state => state.slots), layout = useViewer(state => state.layout), active = useViewer(state => state.active)
  const mode = useViewer(state => state.mode), cpu = useViewer(state => state.cpu), setActive = useViewer(state => state.setActive)
  return <div className={`viewport-grid layout-${layout}`}>{slots.slice(0, layout).map((series, i) => {
    const shared = {slot: i, active: active === i, onActive: () => setActive(i), mode}
    if (!series) return <div className={`empty-viewport ${active === i ? 'active' : ''}`} key={i} onClick={() => setActive(i)}>
      <p>{connected ? 'Select a series from the archive to view it here.' : 'Open MedVision with its launcher to start a protected session.'}</p>
      {connected && layout === 1 && <Button onClick={onImport}><FolderOpen size={16}/> Import a DICOM folder</Button>}
    </div>
    return usesReconstruction(mode, cpu)
      ? <Reconstruction key={`cpu-${i}-${series.series_uid}`} series={series} {...shared}/>
      : <Viewport key={`${i}-${series.series_uid}`} series={series} {...shared} onMetadata={onMetadata}/>
  })}</div>
}
