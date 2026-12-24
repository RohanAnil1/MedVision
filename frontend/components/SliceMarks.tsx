import { useMemo } from 'react'
import { useFindings, visible } from '../lib/findings'

/** Shows where findings lie along the slice slider. `frames` holds one "instance:frame" key per slice. */
export function SliceMarks({frames, seriesUID}: {frames: string[]; seriesUID: string}) {
  const state = useFindings()
  const spans = useMemo(() => {
    if (state.seriesUID !== seriesUID) return []
    const position = new Map(frames.map((key, i) => [key, i]))
    return state.findings.flatMap(finding => {
      const slices = Object.keys(state.outlines[finding.id] ?? {}).flatMap(key => position.get(key) ?? [])
      return slices.length ? [{finding, first: Math.min(...slices), last: Math.max(...slices)}] : []
    }).sort((a, b) => (b.last - b.first) - (a.last - a.first)) // Short marks go on top of long ones.
  }, [state.findings, state.outlines, state.seriesUID, seriesUID, frames.length, frames[0]])
  if (!state.marks || frames.length < 2) return null
  const last = frames.length - 1
  return <div className="slice-marks" aria-hidden="true">{spans.filter(({finding}) => finding.status !== 'rejected' && visible(finding, state)).map(span =>
    <i key={span.finding.id} className={`${span.finding.status} ${span.last - span.first > last / 4 ? 'wide' : ''} ${state.selected === span.finding.id ? 'selected' : ''}`} style={{left: `${span.first / last * 100}%`, width: `${(span.last - span.first) / last * 100}%`}}/>)}</div>
}
