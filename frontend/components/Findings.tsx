import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, CircleHelp, Crosshair, Eye, EyeOff, Flag, RotateCcw, ScanSearch, TriangleAlert, X } from 'lucide-react'
import type { Finding } from '../lib/api'
import { goToImage } from '../lib/commands'
import { useAssistant } from '../lib/assistant'
import { confidence, fromGroq, running, useFindings, visible, type Sensitivity } from '../lib/findings'
import { Button } from './ui/button'

const number = (value: number | null | undefined, digits = 0) => value == null ? '' : value.toLocaleString(undefined, {minimumFractionDigits: digits, maximumFractionDigits: digits})
const volume = (ml: number) => ml < 1 ? `${number(ml * 1000)} mm³` : `${number(ml, 1)} ml`

function Card({finding}: {finding: Finding}) {
  const {selected, set, update} = useFindings()
  const [note, setNote] = useState(finding.note)
  const card = useRef<HTMLLIElement>(null)
  const open = selected === finding.id, m = finding.measurements
  useEffect(() => { if (open) card.current?.scrollIntoView({block: 'nearest'}) }, [open])
  const show = () => { set({selected: finding.id}); void goToImage(finding.series_uid, finding.instance_id, finding.frame).then(result => { if (!result.ok) set({error: result.message}) }) }
  return <li ref={card} className={`finding ${finding.status} ${open ? 'open' : ''}`}>
    <button type="button" className="finding-summary" aria-expanded={open} onClick={show}>
      <span className="finding-title">{finding.label}</span>
      {finding.score != null && <span className="finding-score" title="How sure the detection is, from 0 to 1. Where two models look for the same thing, it is their weighted average, and a model that saw nothing counts as 0. Not a probability of disease.">score {finding.score.toFixed(2)}</span>}
      <span className="finding-place">{finding.location ? finding.location[0].toUpperCase() + finding.location.slice(1) : finding.shape === 'area' ? 'Highlighted area' : 'Location not determined'}</span>
      {m.longest_mm != null && <span className="finding-size">{m.estimated && 'about '}{number(m.longest_mm, 1)} mm</span>}
    </button>
    {finding.sources.length > 1 && <p className="finding-agree"><Check size={13}/>Two models agree</p>}
    {fromGroq(finding) && <p className="finding-agree low"><CircleHelp size={13}/>Groq only, low reliability</p>}
    {finding.second_look && <p className={`finding-agree look-${finding.second_look.verdict}`}>{finding.second_look.verdict === 'agrees' ? <><Check size={13}/>Groq agrees</> : finding.second_look.verdict === 'disagrees' ? <><Flag size={13}/>Groq disagrees, check this one</> : <><CircleHelp size={13}/>Groq is unsure</>}</p>}
    {open && <div className="finding-detail">
      {m.volume_ml != null && <dl><dt>Volume</dt><dd>{m.estimated && 'about '}{volume(m.volume_ml)}</dd><dt>Mean</dt><dd>{number(m.mean)} {finding.units}</dd><dt>Range</dt><dd>{number(m.min)} to {number(m.max)}</dd><dt>Slices</dt><dd>{finding.slices}</dd></dl>}
      {finding.description && <p className="finding-words">{finding.description}</p>}
      {finding.second_look && <p className="finding-words">{finding.second_look.description}</p>}
      <p className="finding-source">{finding.sources.map(source => source.name).join(' and ')}, {confidence(finding)}</p>
      {finding.warnings.map(warning => <p className="finding-warning" key={warning}><TriangleAlert size={13}/>{warning}</p>)}
      <label className="finding-note">Note<textarea rows={2} maxLength={2000} value={note} placeholder="Add a comment to keep with this finding" onChange={e => setNote(e.target.value)} onBlur={() => { if (note !== finding.note) void update(finding.id, {note}) }}/></label>
      <div className="finding-actions">
        {finding.status === 'proposed' ? <><Button variant="default" onClick={() => void update(finding.id, {status: 'accepted', note})}><Check size={15}/> Accept</Button><Button onClick={() => void update(finding.id, {status: 'rejected'})}><X size={15}/> Reject</Button></>
          : <Button onClick={() => void update(finding.id, {status: 'proposed'})}><RotateCcw size={14}/> Undo {finding.status === 'accepted' ? 'accept' : 'reject'}</Button>}
        <Button variant="ghost" size="icon" aria-label="Show on image" title="Show on image" onClick={show}><Crosshair size={16}/></Button>
      </div>
    </div>}
  </li>
}

/** Optional online opinion. Shown under the local results so that it never looks like the main step. */
function GroqActions({onSettings}: {onSettings: () => void}) {
  const {status, review, reviewError, reviewSeries, openPreview, cancelReview} = useAssistant()
  const state = useFindings(), {findings, seriesUID} = state
  // Only what the filters show: every look costs one of a limited number of requests. The server takes 200 at a time, best first.
  const open = findings.filter(finding => finding.status === 'proposed' && !finding.second_look && !fromGroq(finding) && visible(finding, state)).slice(0, 200).map(finding => finding.id)
  if (!status?.active) return <section className="groq"><p className="panel-note">Groq can take an independent second look. <button type="button" onClick={onSettings}>Set it up</button></p></section>
  const busy = review?.status === 'queued' || review?.status === 'running', result = review?.status === 'completed' && reviewSeries === seriesUID ? review.result : null
  return <section className="groq">
    {busy ? <div className="detect-progress"><p aria-live="polite">{review?.label || 'Waiting to start'}</p><progress aria-label="Groq review" max={1} value={review?.progress}/><Button size="small" onClick={() => void cancelReview()}>Stop review</Button></div>
      : <div className="groq-buttons"><Button size="small" disabled={!open.length} onClick={() => openPreview({kind: 'second-look', findings: open})}>Second look{open.length ? ` at ${open.length}` : ''}</Button><Button size="small" onClick={() => openPreview({kind: 'quick'})}>Review whole scan</Button></div>}
    {reviewError && reviewSeries === seriesUID && <p className="problem" role="alert">{reviewError}</p>}
    {result && <p className="panel-note">{review?.kind === 'second-look' ? `Groq agrees with ${result.agrees}, is unsure about ${result.unsure} and disagrees with ${result.disagrees}.` : result.added ? `Groq added ${result.added} ${result.added === 1 ? 'observation' : 'observations'}.` : 'Groq added nothing new. That does not mean the scan is normal.'}{result.unreadable ? ` ${result.unreadable} ${result.unreadable === 1 ? 'answer' : 'answers'} could not be read.` : ''}</p>}
  </section>
}

export function Findings({onSettings}: {onSettings: () => void}) {
  const state = useFindings()
  const {seriesUID, options, run, job, findings, error, set} = state
  const [chosen, setChosen] = useState<string[] | null>(null)
  const [picking, setPicking] = useState(false)
  useEffect(() => { setChosen(null); setPicking(false) }, [seriesUID])
  if (!seriesUID) return <p className="panel-note">Open a series, then run detection to look for findings.</p>
  const busy = running(job)
  const ready = options?.detectors.filter(detector => detector.ready) ?? []
  const picked = chosen ?? ready.map(detector => detector.id)
  const shown = findings.filter(finding => visible(finding, state))
  const groups = [{title: 'To review', items: shown.filter(f => f.status === 'proposed')}, {title: 'Accepted', items: shown.filter(f => f.status === 'accepted')}, {title: 'Rejected', items: shown.filter(f => f.status === 'rejected')}]
  const hidden = findings.filter(f => f.status === 'proposed').length - groups[0].items.length
  const checked = run?.detectors.some(detector => detector.status === 'completed')
  const problems = run?.detectors.filter(detector => detector.status === 'failed') ?? []
  const scored = options?.detectors.some(detector => detector.thresholds)
  return <div className="findings">
    <section className="detect">
      {options && !options.available ? <p className="panel-note">{options.reason}</p> : busy
        ? <div className="detect-progress"><p aria-live="polite">{job?.label || 'Waiting to start'}</p><progress aria-label="Detection" className="mark" max={1} value={job?.progress}/><Button size="small" onClick={() => void state.cancel()}>Stop</Button></div>
        : <><Button variant="mark" disabled={!options || !picked.length} onClick={() => void state.detect(chosen)}><ScanSearch size={17}/> {run ? 'Run detection again' : 'Run detection'}</Button>
          <Button variant="ghost" size="small" aria-expanded={picking} onClick={() => setPicking(!picking)}>{picked.length} of {ready.length} detectors <ChevronDown size={14}/></Button></>}
      {picking && !busy && <ul className="detector-list">{options?.detectors.map(detector => <li key={detector.id}><label><input type="checkbox" disabled={!detector.ready} checked={picked.includes(detector.id)} onChange={e => setChosen(e.target.checked ? [...picked, detector.id] : picked.filter(id => id !== detector.id))}/>{detector.name}</label>{detector.note && <p>{detector.note}</p>}</li>)}</ul>}
      {!run && !busy && options?.available && <p className="panel-note">Models run on this computer. Nothing is uploaded.</p>}
    </section>
    {error && <p className="panel-error" role="alert">{error}</p>}
    <GroqActions onSettings={onSettings}/>
    {(run || !!findings.length) && <>
      <section className="filters">
        {scored && <label>Sensitivity<select value={state.sensitivity} onChange={e => set({sensitivity: e.target.value as Sensitivity})}><option value="high">High, more false alarms</option><option value="balanced">Balanced</option><option value="strict">Strict, may miss more</option></select></label>}
        {options?.kind === 'volume' && <label>Smallest size<select value={state.minimumSize} onChange={e => set({minimumSize: Number(e.target.value)})}><option value={0}>Any</option>{[3, 4, 6, 8, 10].map(mm => <option key={mm} value={mm}>{mm} mm</option>)}</select></label>}
        <div className="filter-row"><label><input type="checkbox" checked={state.showRejected} onChange={e => set({showRejected: e.target.checked})}/> Show rejected</label>
          <Button size="small" variant="ghost" aria-pressed={state.marks} onClick={() => set({marks: !state.marks})}>{state.marks ? <Eye size={15}/> : <EyeOff size={15}/>} Marks {state.marks ? 'on' : 'off'}</Button></div>
      </section>
      {problems.map(detector => <p className="panel-error" key={detector.id}>{detector.name} did not finish: {detector.reason}</p>)}
      {!groups[0].items.length && !groups[1].items.length && <p className="panel-note">{checked ? 'No findings from these detectors at this setting. That does not mean the scan is normal.' : 'No detector could check this scan.'}</p>}
      {groups.map(group => !!group.items.length && <section key={group.title}><h3>{group.title}<span>{group.items.length}</span></h3><ul className="finding-list">{group.items.map(finding => <Card key={finding.id} finding={finding}/>)}</ul></section>)}
      {hidden > 0 && <p className="panel-note">{hidden} more hidden by the filters.</p>}
      {run && <details className="run-detail"><summary>What was checked</summary><ul>{run.detectors.map(detector => <li key={detector.id}><strong>{detector.name}</strong><span>{detector.status === 'completed' ? `${detector.count} found, ${number(detector.seconds, 1)} s, ${detector.mode}` : detector.reason}</span></li>)}</ul>{run.notes.map(note => <p key={note}>{note}</p>)}<p>Ran on {run.device}.</p></details>}
      {!!run?.organs.length && <details className="run-detail"><summary>Structures and volumes ({run.organs.length})</summary><table><tbody>{[...run.organs].sort((a, b) => b.volume_ml - a.volume_ml).map(organ => <tr key={organ.name}><td>{organ.name}</td><td>{organ.cut_off && 'at least '}{volume(organ.volume_ml)}</td></tr>)}</tbody></table></details>}
    </>}
  </div>
}
