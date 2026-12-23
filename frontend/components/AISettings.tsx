import { useEffect, useState } from 'react'
import { json, type AILogEntry, type AIStatus, type AITest } from '../lib/api'
import { post, useAssistant } from '../lib/assistant'
import { Button } from './ui/button'

export function AISettings() {
  const {status, setStatus} = useAssistant()
  const [key, setKey] = useState(''), [message, setMessage] = useState<{text: string; ok: boolean} | null>(null), [busy, setBusy] = useState(false)
  const [models, setModels] = useState<string[]>([]), [log, setLog] = useState<AILogEntry[]>([])
  const loadLog = () => json<AILogEntry[]>('/ai/log').then(setLog).catch(() => undefined)
  useEffect(() => { void useAssistant.getState().load(); void loadLog() }, [])
  async function run(work: () => Promise<string>) {
    setBusy(true); setMessage(null)
    try { setMessage({text: await work(), ok: true}) } catch (error) { setMessage({text: error instanceof Error ? error.message : String(error), ok: false}) } finally { setBusy(false); void loadLog() }
  }
  const change = (values: Partial<AIStatus>) => run(async () => { setStatus(await json<AIStatus>('/ai/settings', post(values, 'PUT'))); return 'Saved.' })
  if (!status) return null
  return <section className="ai-settings">
    <h3>Groq</h3>
    <p>Optional. Adds a copilot and a second look at findings. Groq is an online service: it receives your messages, technical details and the pictures you approve. Names, record numbers and dates are removed first. Detection works without it.</p>
    <label className="settings-row"><input type="checkbox" checked={status.enabled} disabled={busy} onChange={e => void change({enabled: e.target.checked})}/> Use Groq features</label>
    <form className="settings-row" onSubmit={event => { event.preventDefault(); void run(async () => { setStatus(await json<AIStatus>('/ai/key', post({key}, 'PUT'))); setKey(''); return 'Key saved in this computer\'s credential store.' }) }}>
      <input className="text-field key-field" type="password" autoComplete="off" spellCheck={false} aria-label="Groq API key" placeholder={status.key === 'saved' ? 'A key is saved' : status.key === 'environment' ? 'Using GROQ_API_KEY' : 'Paste your Groq API key'} value={key} onChange={e => setKey(e.target.value)}/>
      <Button type="submit" disabled={busy || !key.trim()}>Save key</Button>
      {status.key === 'saved' && <Button variant="ghost" disabled={busy} onClick={() => void run(async () => { setStatus(await json<AIStatus>('/ai/key', {method: 'DELETE'})); return 'Key removed.' })}>Remove key</Button>}
      <Button disabled={busy || !status.active} onClick={() => void run(async () => {
        const result = await json<AITest>('/ai/test', {method: 'POST'})
        setModels(result.models)
        const missing = [...(result.chat_available ? [] : [status.chat_model]), ...(result.vision_available ? [] : [status.vision_model])]
        if (missing.length) throw new Error(`Connected, but this key cannot use ${missing.join(' and ')}. Choose another model below.`)
        return 'Connected. Both models are available.'
      })}>Test connection</Button>
    </form>
    {message && <p aria-live="polite" className={message.ok ? 'saved' : 'problem'}>{message.text}</p>}
    <div className="model-row">{([['chat_model', 'Copilot model'], ['vision_model', 'Vision model']] as const).map(([field, label]) => <label key={field}>{label}
      <select value={status[field]} disabled={busy} onChange={e => void change({[field]: e.target.value})}>{[...new Set([status[field], ...models])].map(name => <option key={name}>{name}</option>)}</select></label>)}</div>
    <p>Groq can keep requests for up to 30 days. To prevent that, turn on Zero Data Retention under Data Controls at console.groq.com.</p>
    <details className="sent-log"><summary>What has been sent ({log.length})</summary>{log.length ? <table><thead><tr><th>Time (UTC)</th><th>Purpose</th><th>Pictures</th><th>Characters</th><th>Result</th></tr></thead><tbody>{log.map(item => <tr key={item.id}><td>{item.sent_at}</td><td>{item.purpose}</td><td>{item.images}</td><td>{item.characters.toLocaleString()}</td><td>{item.status}</td></tr>)}</tbody></table> : <p>Nothing has been sent.</p>}</details>
  </section>
}
