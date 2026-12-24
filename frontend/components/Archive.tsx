import { useEffect, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import { request, type Series, type Study } from '../lib/api'
import { openSeries } from '../lib/commands'
import { activeSeries, useViewer } from '../lib/store'

/** Small rendered image, fetched when it scrolls into view. The local API needs a header, so a plain <img src> cannot be used. */
function Thumbnail({series}: {series: Series}) {
  const frame = useRef<HTMLSpanElement>(null)
  const [url, setUrl] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    let created = ''
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return
      observer.disconnect()
      request(`/instances/${series.preview_instance_id}/preview?size=96`, {signal: controller.signal})
        .then(response => response.blob()).then(blob => { if (!controller.signal.aborted) setUrl(created = URL.createObjectURL(blob)) })
        .catch(() => undefined) // The modality label stays when there is no preview.
    })
    observer.observe(frame.current!)
    return () => { controller.abort(); observer.disconnect(); if (created) URL.revokeObjectURL(created) }
  }, [series.preview_instance_id])
  return <span className="thumbnail" ref={frame}>{url && <img src={url} alt="" draggable={false}/>}<span className="modality">{series.modality}</span></span>
}

const date = (value: string) => /^\d{8}$/.test(value) ? `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6)}` : value || 'No date'

export function Archive({studies, connected, onError}: {studies: Study[]; connected: boolean; onError: (message: string) => void}) {
  const [query, setQuery] = useState('')
  const selected = useViewer(state => activeSeries(state)?.series_uid)
  const filtered = studies.filter(study => JSON.stringify(study).toLowerCase().includes(query.toLowerCase()))
  return <aside className="archive" aria-label="Study archive">
    <div className="search"><Search size={15}/><input aria-label="Filter studies" placeholder="Filter studies" value={query} onChange={e => setQuery(e.target.value)}/></div>
    <div className="study-list">
      {filtered.map(study => <section className="study" key={study.study_uid}>
        <div className="study-name">{study.patient_name.replaceAll('^', ' ').trim() || 'Unnamed patient'}</div>
        <div className="study-meta">{study.patient_id || 'No patient ID'}, {date(study.study_date)}</div>
        {study.study_description && <p>{study.study_description}</p>}
        {study.series.map(series => <button type="button" className={`series ${selected === series.series_uid ? 'selected' : ''}`} aria-pressed={selected === series.series_uid} key={series.series_uid}
          onClick={() => void openSeries(series).catch(error => onError(String(error)))}>
          <Thumbnail series={series}/>
          <span className="series-text"><strong>{series.description || 'Unnamed series'}</strong><span>{series.frame_count} {series.frame_count === 1 ? 'frame' : 'frames'}</span></span>
        </button>)}
      </section>)}
      {connected && !studies.length && <p className="archive-empty">No studies yet. Import a DICOM folder and it will be listed here. Images stay on this computer.</p>}
      {!!studies.length && !filtered.length && <p className="archive-empty">No study matches “{query}”.</p>}
    </div>
  </aside>
}
