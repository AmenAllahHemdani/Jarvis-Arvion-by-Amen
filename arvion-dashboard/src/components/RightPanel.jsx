import { useState, useRef, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Upload, Send, Mic, MicOff, Maximize2 } from 'lucide-react'

export default function RightPanel({ logs, chat, micMuted, onSend, onToggleMic, onUpload }) {
  const [input, setInput] = useState('')
  const [over, setOver] = useState(false)
  const logRef = useRef(null)
  const chatRef = useRef(null)
  const fileRef = useRef(null)

  useEffect(() => { if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight }, [logs])
  useEffect(() => { if (chatRef.current) chatRef.current.scrollTop = chatRef.current.scrollHeight }, [chat])

  const submit = () => { const v = input.trim(); if (!v) return; onSend(v); setInput('') }
  const toggleFs = () => {
    if (!document.fullscreenElement) document.documentElement.requestFullscreen?.()
    else document.exitFullscreen?.()
  }

  return (
    <div className="flex flex-col gap-2.5 min-h-0 overflow-hidden">
      {/* ◆ ACTIVITY LOG */}
      <div className="panel">
        <div className="sec">◆ ACTIVITY LOG <span className="dots">• • •</span></div>
        <div ref={logRef} className="h-[98px] overflow-hidden bg-[#040c14] border border-hud-border rounded px-2.5 py-2 text-[10.5px] leading-relaxed">
          {logs.map((l, i) => (
            <div key={i}><span className="text-cyan-900/90 text-cyan-neon/50">{l.ts}</span> <span className="text-amber-bright">{l.msg}</span></div>
          ))}
        </div>
      </div>

      {/* ◆ CONVERSATION / CHAT */}
      <div className="panel flex-1 flex flex-col min-h-0">
        <div className="sec">◆ CONVERSATION / CHAT <span className="dots">• • •</span></div>
        <div ref={chatRef} className="flex-1 overflow-y-auto bg-[#040c14] border border-hud-border rounded p-2.5 flex flex-col gap-2.5 min-h-[70px]">
          <AnimatePresence initial={false}>
            {chat.map((m, i) => (
              <motion.div
                key={i}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                className={m.role === 'user'
                  ? 'self-end max-w-[82%] text-[11px] leading-snug rounded-xl px-2.5 py-1.5 bg-cyan-neon/15 border border-hud-border2 text-white'
                  : 'self-start max-w-[85%] text-[11px] leading-snug rounded-xl px-2.5 py-1.5 bg-[rgba(8,16,28,.55)] border border-hud-border text-hud-txt flex gap-2'}
              >
                {m.role === 'ai' && <span className="text-cyan-neon">◉</span>}
                <span>{m.text}</span>
              </motion.div>
            ))}
          </AnimatePresence>
        </div>
      </div>

      {/* ◆ FILE UPLOAD */}
      <div className="panel">
        <div className="sec">◆ FILE UPLOAD <span className="dots">• • •</span></div>
        <input ref={fileRef} type="file" className="hidden"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) onUpload(f.name) }} />
        <div
          onClick={() => fileRef.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true) }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onUpload(f.name) }}
          className={'rounded-md border-[1.5px] border-dashed text-center py-3.5 cursor-pointer transition ' +
            (over ? 'border-cyan-neon text-cyan-neon bg-cyan-neon/10' : 'border-hud-border2 text-hud-dim hover:border-cyan-neon hover:text-cyan-neon')}
        >
          <Upload className="w-5 h-5 mx-auto text-cyan-neon mb-1" />
          <div className="text-[10px]">Drop file here or click to browse</div>
          <div className="flex justify-center gap-1.5 mt-2">
            {['CSV', 'TXT', 'JSON', 'IMG'].map((c) => (
              <span key={c} className="text-[8px] border border-hud-border rounded px-1.5 py-0.5 text-hud-dim">{c}</span>
            ))}
          </div>
        </div>
      </div>

      {/* ◆ COMMAND INPUT */}
      <div className="panel">
        <div className="sec">◆ COMMAND INPUT <span className="dots">• • •</span></div>
        <div className="flex gap-1.5">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && submit()}
            placeholder="Type a command or ask J.A.R.V.I.S. anything…"
            className="flex-1 bg-[#040c14] border border-hud-border2 rounded-md text-hud-txt text-[11px] px-2.5 py-2 outline-none focus:border-cyan-neon focus:shadow-glow placeholder:text-hud-dim"
          />
          <button onClick={submit} className="w-10 rounded-md border border-hud-border2 bg-[rgba(8,16,28,.55)] text-cyan-neon hover:border-cyan-neon hover:bg-cyan-neon/20 grid place-items-center">
            <Send className="w-4 h-4" />
          </button>
        </div>
        <button
          onClick={onToggleMic}
          className={'w-full h-[34px] mt-2 rounded-md flex items-center justify-center gap-2 text-[11px] tracking-wider transition ' +
            (micMuted
              ? 'bg-plasma-dark/50 border border-plasma/50 text-plasma'
              : 'bg-emerald-900/40 border border-emerald-700/50 text-emerald-400')}
        >
          {micMuted ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
          {micMuted ? 'MICROPHONE MUTED' : 'MICROPHONE ACTIVE'}
        </button>
        <button onClick={toggleFs} className="w-full mt-1.5 rounded-md border border-white/10 text-[9.5px] text-hud-dim py-1.5 flex items-center justify-center gap-1.5 hover:text-cyan-neon hover:border-hud-border2">
          <Maximize2 className="w-3 h-3" /> [ ] FULLSCREEN (F11)
        </button>
      </div>
    </div>
  )
}
