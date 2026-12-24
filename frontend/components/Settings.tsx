import { useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { FolderOpen, X } from 'lucide-react'
import { AISettings } from './AISettings'
import { Button } from './ui/button'
import { json } from '../lib/api'
import type { components } from '../lib/generated-api'

export function Settings({onClose}: {onClose: () => void}) {
  const [path, setPath] = useState(''), [saved, setSaved] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => {
    let disposed = false
    json<components['schemas']['SettingsResponse']>('/settings').then(settings => { if (!disposed) { setPath(settings.storage_path); setSaved(settings.storage_path) } }).catch(error => { if (!disposed) setError(String(error)) })
    return () => { disposed = true }
  }, [])
  async function select() { try { const chosen = await window.medvision?.chooseStorage(); if (chosen) setPath(chosen) } catch (error) { setError(String(error)) } }
  async function save() {
    setBusy(true); setError('')
    try {
      const result = await json<{storage_path: string}>('/settings/storage', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path})})
      setPath(result.storage_path); setSaved(result.storage_path)
    } catch (error) { setError(error instanceof Error ? error.message : String(error)) } finally { setBusy(false) }
  }
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose() }}><Dialog.Portal><Dialog.Overlay className="settings-overlay"/>
    <Dialog.Content className="settings-dialog" aria-describedby={undefined}>
      <div className="flex justify-between items-center"><Dialog.Title asChild><h2>Settings</h2></Dialog.Title><Dialog.Close asChild><Button variant="ghost" size="icon" aria-label="Close settings"><X size={17}/></Button></Dialog.Close></div>
      <section>
        <h3><label htmlFor="study-storage-path" style={{font: 'inherit', color: 'inherit'}}>Study storage folder</label></h3>
        <p>New studies are stored here. Existing studies stay in their current folders and remain in the archive.</p>
        <div className="settings-row"><input id="study-storage-path" aria-label="Study storage folder" className="text-field" value={path} onChange={e => setPath(e.target.value)} placeholder="Absolute local folder path"/></div>
        <div className="settings-row">{window.medvision && <Button onClick={() => void select()}><FolderOpen size={16}/> Choose folder</Button>}
          <Button variant="default" onClick={() => void save()} disabled={busy || !path || path === saved}>{busy ? 'Saving…' : 'Save storage location'}</Button>
          {path === saved && saved && <p role="status" className="saved">Storage location saved</p>}</div>
        {error && <p role="alert" className="problem">{error}</p>}
      </section>
      <AISettings/>
    </Dialog.Content></Dialog.Portal></Dialog.Root>
}
