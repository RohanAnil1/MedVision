import { useEffect, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { Button } from './components/ui/button'
import { Archive } from './components/Archive'
import { CommandPalette } from './components/CommandPalette'
import { OutboundPreview } from './components/OutboundPreview'
import { Inspector, PanelRail } from './components/Inspector'
import { Settings } from './components/Settings'
import { ToolRail } from './components/ToolRail'
import { TopBar } from './components/TopBar'
import { ViewBar } from './components/ViewBar'
import { ViewportGrid } from './components/ViewportGrid'
import { json, setSession, type Job, type Study } from './lib/api'
import { useAssistant } from './lib/assistant'
import { initializeImaging, preferredCPURendering } from './lib/cornerstone'
import { running, useFindings } from './lib/findings'
import { handleShortcut } from './lib/shortcuts'
import { activeSeries, useViewer } from './lib/store'

export function App() {
  const [connected, setConnected] = useState(false)
  const [studies, setStudies] = useState<Study[]>([])
  const [job, setJob] = useState<Job | null>(null)
  const [status, setStatus] = useState('Local archive ready')
  const [error, setError] = useState('')
  const [metadata, setMetadata] = useState<Record<string, unknown> | null>(null)
  const [showSettings, setShowSettings] = useState(false)
  const [showPalette, setShowPalette] = useState(false)
  const uploadRef = useRef<HTMLInputElement>(null)
  const folderRef = useRef<HTMLInputElement>(null)
  const seriesUID = useViewer(state => activeSeries(state)?.series_uid ?? '')
  const detection = useFindings(state => state.job)
  const preview = useAssistant(state => state.preview), online = useAssistant(state => state.status?.active ?? false)
  const refresh = async () => setStudies(await json<Study[]>('/studies'))

  useEffect(() => {
    let cancelled = false
    async function connect() {
      const token = window.medvision ? await window.medvision.session() : (await (await fetch('/session')).json()).token
      if (!token) throw new Error('Start this workstation using the MedVision launcher.')
      setSession(token)
      const data = await json<Study[]>('/studies')
      await initializeImaging()
      if (cancelled) return
      useViewer.getState().setCPU(preferredCPURendering())
      setStudies(data); setConnected(true)
      void useAssistant.getState().load()
    }
    connect().catch(() => { if (!cancelled) setError('Start MedVision with npm start or the desktop launcher, then open its launch page.') })
    return () => { cancelled = true }
  }, [])
  useEffect(() => { if (connected) void useFindings.getState().load(seriesUID) }, [connected, seriesUID])
  useEffect(() => {
    const listener = (event: KeyboardEvent) => handleShortcut(event, () => setShowPalette(true))
    window.addEventListener('keydown', listener)
    return () => window.removeEventListener('keydown', listener)
  }, [])
  useEffect(() => {
    if (!job || !['queued', 'running'].includes(job.status)) return
    const timer = setInterval(async () => {
      try {
        const next = await json<Job>(`/jobs/${job.id}`)
        setJob(next)
        if (next.status === 'completed' || next.status === 'cancelled') {
          await refresh()
          const result = next.result
          setStatus(`${next.status === 'cancelled' ? 'Cancelled. ' : ''}${result?.imported || 0} imported, ${result?.duplicates || 0} already in the archive, ${result?.errors.length || 0} errors`)
          if (result?.errors.length) setError(result.errors.slice(0, 8).map(e => `${e.file}: ${e.message}`).join('\n'))
        } else if (next.status === 'failed') setError(next.error || 'Import failed.')
      } catch (error) { setError(String(error)) }
    }, 400)
    return () => clearInterval(timer)
  }, [job?.id, job?.status])

  async function importFiles(files: FileList | null) {
    if (!files?.length) return
    const form = new FormData()
    for (const file of Array.from(files)) form.append('files', file, file.webkitRelativePath || file.name)
    setError(''); setStatus('Importing into the local archive…')
    try { setJob(await json<Job>('/imports', {method: 'POST', body: form})) } catch (error) { setError(String(error)) }
    if (uploadRef.current) uploadRef.current.value = ''
    if (folderRef.current) folderRef.current.value = ''
  }
  async function inspect(id: string) {
    try { setMetadata(await json<Record<string, unknown>>(`/instances/${id}/metadata`)) } catch (error) { setError(String(error)) }
  }
  const importing = job?.status === 'queued' || job?.status === 'running'
  const importFolder = () => folderRef.current?.click(), importSelected = () => uploadRef.current?.click()
  return <div className="workstation">
    <TopBar online={online} ready={connected && !importing} connected={connected} onFolder={importFolder} onFiles={importSelected} onSettings={() => setShowSettings(true)} onPalette={() => setShowPalette(true)}/>
    <input ref={uploadRef} type="file" multiple className="hidden" onChange={e => void importFiles(e.target.files)}/>
    <input ref={folderRef} type="file" multiple {...{webkitdirectory: '', directory: ''}} className="hidden" onChange={e => void importFiles(e.target.files)}/>
    <main className="workspace">
      <Archive studies={studies} connected={connected} onError={setError}/>
      <ToolRail/>
      <div className="viewing-area">
        <ViewBar/>
        <ViewportGrid connected={connected} onImport={importFolder} onMetadata={id => void inspect(id)}/>
      </div>
      <Inspector metadata={metadata} onError={setError} onSettings={() => setShowSettings(true)}/>
      <PanelRail/>
    </main>
    {error && <div className="error-banner" role="alert"><span>{error}</span><Button size="icon" variant="ghost" aria-label="Dismiss error" onClick={() => setError('')}><X size={16}/></Button></div>}
    <footer className="status-bar">
      <span className={`status-dot ${connected ? 'connected' : ''}`}/><span>{connected ? status : 'Waiting for the launch session'}</span>
      {importing && <><progress aria-label="Import progress" max={1} value={job.progress}/><Button variant="ghost" size="small" onClick={() => void json(`/jobs/${job.id}/cancel`, {method: 'POST'})}>Cancel import</Button></>}
      {running(detection) && <><span className="status-separator"/><span>Detection: {detection?.label || 'waiting'}</span><progress aria-label="Detection progress" className="mark" max={1} value={detection?.progress}/></>}
      <div className="flex-1"/><span>For research and education. Not a medical device.</span>
    </footer>
    {showSettings && <Settings onClose={() => setShowSettings(false)}/>}
    {preview && seriesUID && <OutboundPreview preview={preview}/>}
    {showPalette && <CommandPalette studies={studies} onClose={() => setShowPalette(false)} onSettings={() => setShowSettings(true)} onImport={importFolder}/>}
  </div>
}
