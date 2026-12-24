import { useEffect, useRef, useState } from 'react'
import { ArrowUp, Check, CircleAlert, Square } from 'lucide-react'
import { useAssistant } from '../lib/assistant'
import { Button } from './ui/button'

const EXAMPLES = ['Show the largest finding', 'Switch to a lung window and the coronal view', 'Which detectors ran, and what did they find?']

export function Copilot({onSettings}: {onSettings: () => void}) {
  const {status, messages, busy, waiting, send, stop, clear} = useAssistant()
  const [text, setText] = useState('')
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({block: 'end'}) }, [messages, busy])
  if (!status?.active) return <div className="copilot-off">
    <p>Ask for a view, a slice or a finding in your own words. The copilot runs on Groq, an online service, so it is off until you turn it on.</p>
    <p>It receives your message and technical details such as slice numbers and measurements. Names, record numbers and dates are removed first.</p>
    <Button variant="default" onClick={onSettings}>{status?.enabled ? 'Add a Groq key' : 'Set up Groq'}</Button>
  </div>
  const submit = () => { if (!busy && text.trim()) { void send(text); setText('') } }
  return <div className="copilot">
    <div className="chat" role="log" aria-label="Conversation">
      {!messages.length && <div className="chat-empty"><p>What would you like to see?</p>{EXAMPLES.map(example => <button type="button" key={example} onClick={() => void send(example)}>{example}</button>)}</div>}
      {messages.map((message, i) => <div className={`chat-message ${message.role}`} key={message.id}>
        {!!message.actions.length && <ul>{message.actions.map((action, n) => <li key={n} className={action.ok ? '' : 'failed'}>{action.ok ? <Check size={13}/> : <CircleAlert size={13}/>}<span>{action.text}</span></li>)}</ul>}
        {message.text && <p>{message.text.trim()}</p>}
        {message.error && <p className="problem">{message.error}</p>}
        {busy && i === messages.length - 1 && !message.text && <p className="thinking">{waiting ? `Waiting ${waiting} s for Groq's rate limit` : 'Working'}</p>}
      </div>)}
      <div ref={end}/>
    </div>
    <form onSubmit={event => { event.preventDefault(); submit() }}>
      <textarea aria-label="Message to the copilot" rows={2} maxLength={4000} placeholder="Ask about this scan" value={text} onChange={e => setText(e.target.value)}
        onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit() } }}/>
      {busy ? <Button size="icon" aria-label="Stop answering" title="Stop answering" onClick={() => void stop()}><Square size={14}/></Button>
        : <Button size="icon" variant="default" type="submit" aria-label="Send message" title="Send message" disabled={!text.trim()}><ArrowUp size={17}/></Button>}
    </form>
    <div className="chat-foot"><span>Can be wrong. Not for diagnosis.</span>{!!messages.length && !busy && <button type="button" onClick={clear}>Clear</button>}</div>
  </div>
}
