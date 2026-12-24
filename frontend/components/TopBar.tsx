import { FolderOpen, Search, Settings as SettingsIcon, Upload } from 'lucide-react'
import { Button } from './ui/button'

interface Props { online: boolean; ready: boolean; connected: boolean; onFolder: () => void; onFiles: () => void; onSettings: () => void; onPalette: () => void }
export function TopBar({online, ready, connected, onFolder, onFiles, onSettings, onPalette}: Props) {
  return <header className="app-header">
    <div className="brand"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><rect x="2" y="3" width="20" height="18" rx="2.5" fill="currentColor"/><path d="M7 15.5c1.8-6.4 6.6-8.2 9.6-5.4 2.4 2.3.4 6.3-3 5.9-2.7-.3-3-3.4-.9-4.1" fill="none" stroke="var(--mark-deep)" strokeWidth="2" strokeLinecap="round"/></svg><strong>MedVision</strong></div>
    <button type="button" className="palette-trigger" onClick={onPalette} disabled={!connected}><Search size={15}/><span>Search studies or run a command</span><kbd>Ctrl K</kbd></button>
    <Button onClick={onFolder} disabled={!ready}><FolderOpen size={16}/> Import folder</Button>
    <Button onClick={onFiles} disabled={!ready}><Upload size={16}/> Files</Button>
    <button type="button" className={`online ${online ? 'on' : ''}`} disabled={!connected} onClick={onSettings} title={online ? 'Groq features are on. Approved pictures and messages can leave this computer.' : 'Nothing leaves this computer.'}>{online ? 'Groq on' : 'Offline'}</button>
    <Button size="icon" variant="ghost" aria-label="Workstation settings" title="Workstation settings" disabled={!connected} onClick={onSettings}><SettingsIcon size={18}/></Button>
  </header>
}
