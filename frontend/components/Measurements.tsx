import { useEffect, useState } from 'react'
import { FileDown, Trash2 } from 'lucide-react'
import { json, request } from '../lib/api'
import { notifyMeasurements, type SavedAnnotation } from '../lib/annotations'
import { tools } from '../lib/cornerstone'
import { useFindings } from '../lib/findings'
import { Button } from './ui/button'

export function Measurements({seriesUID, onError}: {seriesUID:string;onError:(text:string)=>void}) {
  const [items,setItems]=useState<SavedAnnotation[]>([])
  useEffect(() => {
    let disposed=false
    const refresh=()=>json<SavedAnnotation[]>(`/series/${seriesUID}/annotations`).then(result=>{if(!disposed)setItems(result)}).catch(error=>{if(!disposed)onError(String(error))})
    void refresh()
    window.addEventListener('medvision:measurements',refresh)
    return()=>{disposed=true;window.removeEventListener('medvision:measurements',refresh)}
  },[seriesUID])
  async function remove(id:string) {
    try {await json(`/annotations/${id}`,{method:'DELETE'});tools.annotation.state.removeAnnotation(id);notifyMeasurements();void useFindings.getState().load(seriesUID) /* Deleting an accepted finding's measurement reopens it. */} catch(error){onError(String(error))}
  }
  async function exportFile(format:'csv'|'json'|'pdf') {
    try {
      const response=await request(`/series/${seriesUID}/exports/measurements?format=${format}`)
      const bytes=await response.arrayBuffer()
      const name=format==='pdf'?'MedVision-report.pdf':`MedVision-measurements.${format}`
      if(window.medvision) await window.medvision.save(name,bytes)
      else {const url=URL.createObjectURL(new Blob([bytes],{type:response.headers.get('Content-Type')!}));const link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
    } catch(error){onError(String(error))}
  }
  return <div className="measurement-panel"><p className="panel-note">{items.length?`${items.length} saved in this series.`:'No saved measurements in this series. Draw on a 2D stack, or accept a finding.'} Values use the calibration of the referenced image.</p>
    <div className="export-row"><span>Export</span>{(['csv','json','pdf'] as const).map(format=><Button size="small" key={format} onClick={()=>void exportFile(format)}><FileDown size={14}/>{format.toUpperCase()}</Button>)}</div>
    {items.map(item=><div className="measurement-item" key={item.id}><div className="measurement-head"><strong>{item.text?.startsWith('AI-assisted')?<span className="assisted">{item.text}</span>:item.tool}<small>frame {item.frame+1}</small></strong><Button variant="ghost" size="icon" title="Delete measurement" aria-label="Delete measurement" onClick={()=>void remove(item.id)}><Trash2 size={15}/></Button></div>{Object.entries(item.result).filter(([key])=>['length','angle','area','mean','std','min','max','volume_ml'].includes(key)).map(([key,value])=><div key={key}><span>{key==='volume_ml'?'volume':key}</span><span>{typeof value==='number'?value.toFixed(2):value} {key==='length'?item.units:key==='angle'?'°':key==='area'?`${item.units}²`:key==='volume_ml'?'ml':''}</span></div>)}</div>)}
  </div>
}
