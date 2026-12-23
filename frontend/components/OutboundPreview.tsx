import { useEffect, useRef, useState, type PointerEvent } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { TriangleAlert, Undo2, X } from 'lucide-react'
import { json, request, type ImagePermission, type ReviewPreview } from '../lib/api'
import { post, useAssistant, viewerState, type PreviewRequest } from '../lib/assistant'
import { useFindings } from '../lib/findings'
import { Button } from './ui/button'

type Mask = ImagePermission['masks'][number]
const titles = {'second-look': 'Second look by Groq', quick: 'Quick review by Groq', deep: 'Deep review by Groq', pictures: 'Let the copilot see this series'}
const about = {
  'second-look': 'Each finding goes to a vision model as one picture with close-ups. It is not told what the detector reported.',
  quick: 'Up to 27 slices spread across the scan, in two contrast settings.', deep: 'Every slice, in every contrast setting that suits this scan.',
  pictures: 'The copilot can then send the image on screen when you ask about it.',
}

/** Drag on the picture to cover written text. Positions are fractions of the image, so they hold for every slice. */
function MaskEditor({url, masks, disabled, onAdd}: {url: string; masks: Mask[]; disabled: boolean; onAdd: (mask: Mask) => void}) {
  const frame = useRef<HTMLDivElement>(null)
  const [start, setStart] = useState<[number, number] | null>(null), [now, setNow] = useState<[number, number]>([0, 0])
  const at = (event: PointerEvent): [number, number] => {
    const box = frame.current!.getBoundingClientRect()
    return [Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)), Math.max(0, Math.min(1, (event.clientY - box.top) / box.height))]
  }
  const drawn: Mask | null = start && [Math.min(start[0], now[0]), Math.min(start[1], now[1]), Math.max(start[0], now[0]), Math.max(start[1], now[1])]
  return <div className="mask-editor" ref={frame} role="img" aria-label="Image to check. Drag to cover written text."
    onPointerDown={event => { if (disabled) return; event.currentTarget.setPointerCapture(event.pointerId); const point = at(event); setStart(point); setNow(point) }}
    onPointerMove={event => { if (start) setNow(at(event)) }}
    onPointerUp={() => { if (drawn && drawn[2] - drawn[0] > 0.005 && drawn[3] - drawn[1] > 0.005) onAdd(drawn); setStart(null) }}>
    <img src={url} alt="" draggable={false}/>
    {[...masks, ...(drawn ? [drawn] : [])].map((mask, i) => <i key={i} style={{left: `${mask[0] * 100}%`, top: `${mask[1] * 100}%`, width: `${(mask[2] - mask[0]) * 100}%`, height: `${(mask[3] - mask[1]) * 100}%`}}/>)}
  </div>
}

export function OutboundPreview({preview}: {preview: PreviewRequest}) {
  const {openPreview, startReview} = useAssistant()
  const seriesUID = useFindings(state => state.seriesUID)
  const [kind, setKind] = useState(preview.kind)
  const [permission, setPermission] = useState<ImagePermission | null>(null), [data, setData] = useState<ReviewPreview | null>(null)
  const [image, setImage] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const masks = permission?.masks ?? []
  useEffect(() => {
    let disposed = false, created = ''
    const view = viewerState()
    json<ImagePermission>(`/series/${seriesUID}/ai/images`).then(result => { if (!disposed) setPermission(result) }).catch(error => { if (!disposed) setError(String(error)) })
    const source = view.instance_id ? Promise.resolve(view.instance_id) : json<{id: string}[]>(`/series/${seriesUID}/instances`).then(items => items[Math.floor(items.length / 2)].id)
    void source.then(id => request(`/instances/${id}/preview?frame=${view.frame ?? 0}&size=1024`)).then(response => response.blob())
      .then(blob => { if (!disposed) setImage(created = URL.createObjectURL(blob)) }).catch(() => undefined)
    return () => { disposed = true; if (created) URL.revokeObjectURL(created) }
  }, [seriesUID])
  useEffect(() => {
    if (kind === 'pictures' || !permission) return
    let disposed = false
    setData(null); setError('')
    json<ReviewPreview>(`/series/${seriesUID}/ai/preview`, post({kind, findings: preview.findings ?? null})).then(result => { if (!disposed) setData(result) }).catch(error => { if (!disposed) setError(error instanceof Error ? error.message : String(error)) })
    return () => { disposed = true }
  }, [kind, seriesUID, JSON.stringify(masks), !permission])
  async function save(next: Mask[], approved: boolean) {
    setBusy(true); setError('')
    try { setPermission(await json<ImagePermission>(`/series/${seriesUID}/ai/images`, post({masks: next, approved}, 'PUT'))); return true } catch (error) { setError(String(error)); return false } finally { setBusy(false) }
  }
  async function send() {
    if (!await save(masks, true)) return
    openPreview(null)
    if (kind !== 'pictures') void startReview(seriesUID, kind, preview.findings)
  }
  const pictures = data?.requests.flatMap(item => item.images) ?? []
  const size = data?.estimate
  return <Dialog.Root open onOpenChange={open => { if (!open) openPreview(null) }}><Dialog.Portal><Dialog.Overlay className="settings-overlay"/>
    <Dialog.Content className="settings-dialog outbound">
      <header><Dialog.Title asChild><h2>{titles[kind]}</h2></Dialog.Title><Dialog.Close asChild><Button variant="ghost" size="icon" aria-label="Close preview"><X size={17}/></Button></Dialog.Close></header>
      <Dialog.Description>{about[kind]} Check the pictures before anything leaves this computer.</Dialog.Description>
      {(kind === 'quick' || kind === 'deep') && <div className="segmented" role="group" aria-label="Review type">{(['quick', 'deep'] as const).map(item => <Button key={item} size="small" variant={kind === item ? 'default' : 'ghost'} aria-pressed={kind === item} onClick={() => setKind(item)}>{item === 'quick' ? 'Quick' : 'Deep'}</Button>)}</div>}
      {permission?.warning && <p className="outbound-warning"><TriangleAlert size={16}/>{permission.warning}</p>}
      <div className="outbound-columns">
        <section><h3>Cover written text</h3><p>Drag over any name, number or date. The same area is covered in every image.</p>
          {image ? <MaskEditor url={image} masks={masks} disabled={busy} onAdd={mask => void save([...masks, mask], false)}/> : <div className="mask-editor loading"/>}
          <Button size="small" disabled={!masks.length || busy} onClick={() => void save(masks.slice(0, -1), false)}><Undo2 size={14}/> Remove last cover</Button></section>
        {kind !== 'pictures' && <section><h3>Exactly what Groq receives</h3>
          {data ? <><div className="outbound-pictures">{pictures.map((source, i) => <img key={i} src={source} alt={`Outgoing picture ${i + 1} of ${pictures.length}`} loading="lazy"/>)}</div>
            <details><summary>Text sent with the pictures</summary>{[...new Set(data.requests.map(item => item.text))].map(text => <p key={text}>{text}</p>)}</details></> : !error && <p aria-live="polite">Preparing pictures…</p>}</section>}
      </div>
      {error && <p role="alert" className="problem">{error}</p>}
      <footer>
        <p>{size ? `${size.images} ${size.images === 1 ? 'picture' : 'pictures'} in ${size.requests} ${size.requests === 1 ? 'request' : 'requests'}, about ${size.tokens.toLocaleString()} tokens. On Groq's free plan this takes about ${size.free_minutes} ${size.free_minutes === 1 ? 'minute' : 'minutes'}.` : 'Your approval covers this series only.'}</p>
        <Button onClick={() => openPreview(null)}>Cancel</Button>
        <Button variant="default" disabled={busy || !permission || (kind !== 'pictures' && !data)} onClick={() => void send()}>{kind === 'pictures' ? 'Allow pictures of this series' : 'Send to Groq'}</Button>
      </footer>
    </Dialog.Content></Dialog.Portal></Dialog.Root>
}
