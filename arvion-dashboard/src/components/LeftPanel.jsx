import { useState } from 'react'
import {
  Play, SkipBack, SkipForward, Pause, Youtube,
} from 'lucide-react'
import Gauge from './Gauge.jsx'
import Sparkline from './Sparkline.jsx'

const MACROS = [
  { l1: 'SYSTEM', l2: 'DIAGNOSTICS', log: 'SYS: Diagnostics — CPU nominal, all systems stable.' },
  { l1: 'SECURITY', l2: 'SCAN', log: 'SEC: Security sweep — firewall active, 0 threats detected.' },
  { l1: 'PROTOCOL:', l2: 'HOME', log: 'PROTOCOL HOME: comfort profile engaged.' },
  { l1: 'PERFORMANCE', l2: 'BOOST', log: 'PERF: Boost — memory reclaimed, caches flushed.' },
  { l1: 'FLIGHT', l2: 'READINESS', log: 'AVIONICS: Flight readiness — all systems green.' },
  { l1: 'BACKUP &', l2: 'SYNC', log: 'BACKUP: Snapshot + sync complete, integrity verified.' },
  { l1: 'SILENT', l2: 'MODE', log: 'AUDIO: Silent mode — output muted.' },
  { l1: 'REBOOT', l2: 'CORE', log: 'CORE: Reboot sequence — re-initializing cognition matrix…' },
]

const p = (n) => String(n).padStart(2, '0')
const fmtUp = (s) => `${p((s / 3600) | 0)}:${p(((s / 60) | 0) % 60)}:${p(s % 60)}`

export default function LeftPanel({ metrics, onMacro }) {
  const [playing, setPlaying] = useState(true)
  const [vol, setVol] = useState(72)

  return (
    <div className="flex flex-col gap-2.5 min-h-0 overflow-hidden">
      {/* ◆ SYS MONITOR */}
      <div className="panel">
        <div className="sec">◆ SYS MONITOR <span className="dots">• • •</span></div>
        <div className="grid grid-cols-2 gap-2.5">
          <Gauge label="CPU" value={metrics.cpu} display={`${Math.round(metrics.cpu)}%`} sub="LOAD" color="#00E5FF" />
          <Gauge label="MEM" value={metrics.mem} display={`${Math.round(metrics.mem)}%`} sub="MEMORY" color="#FF9F00" />
          <Gauge label="GPU" value={metrics.gpu} display={`${Math.round(metrics.gpu)}%`} sub="GPU LOAD" color="#00E5FF" />
          <Gauge label="TMP" value={metrics.tmp} display={`${metrics.tmp}°C`} sub="SYS TEMP" color="#00E5FF" />
        </div>
        <div className="flex items-center gap-2 mt-2">
          <b className="text-emerald-400 text-[12px] whitespace-nowrap">NET: {metrics.net} KB/s</b>
          <div className="flex-1"><Sparkline /></div>
        </div>
        <div className="mt-2 text-[11px] leading-relaxed">
          <div className="text-emerald-400">UPTIME: <b className="text-white">{fmtUp(metrics.uptime)}</b></div>
          <div>PROCESSES: <b className="text-white">516</b></div>
          <div className="text-amber-bright">OS: macOS // ARVION AI</div>
        </div>
      </div>

      {/* ◆ BUILT-IN COMMANDS */}
      <div className="panel">
        <div className="sec">◆ BUILT-IN COMMANDS <span className="dots">• • •</span></div>
        <div className="text-[8.5px] text-hud-dim tracking-wider -mt-1 mb-2">DIRECT EXECUTABLE MACROS // AUTOMATION</div>
        <div className="grid grid-cols-2 gap-1.5">
          {MACROS.map((m, i) => (
            <button
              key={i}
              onClick={() => onMacro(m)}
              className="group flex items-center gap-1.5 text-left rounded-md border border-white/10 border-l-[3px] border-l-emerald-600
                         bg-gradient-to-b from-[rgba(12,40,55,.5)] to-[rgba(5,12,20,.5)] px-2 py-[7px] text-[9px] leading-tight
                         transition hover:border-cyan-neon hover:border-l-cyan-neon hover:text-white hover:bg-cyan-neon/15
                         active:bg-cyan-neon active:text-obsidian-900"
            >
              <Play className="w-3 h-3 text-cyan-neon group-active:text-obsidian-900 shrink-0" />
              <span className="flex-1">{m.l1}<br />{m.l2}</span>
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 shadow-[0_0_6px_#34d399] shrink-0" />
            </button>
          ))}
        </div>
      </div>

      {/* ◆ NOW PLAYING */}
      <div className="panel flex-1 min-h-0">
        <div className="sec">◆ NOW PLAYING <span className="dots">• • •</span></div>
        <div className="flex items-center gap-1.5 text-[9.5px] text-hud-dim mb-1.5">
          <Youtube className="w-3.5 h-3.5 text-plasma" /> YouTube
        </div>
        <div className="relative h-[62px] rounded border border-hud-border2 overflow-hidden
                        bg-[linear-gradient(135deg,#6a1030,#b02a5b_55%,#2a0818)]">
          <span className="absolute top-1 left-1 w-2.5 h-2.5 border-t-2 border-l-2 border-cyan-neon/80" />
          <span className="absolute bottom-1 right-1 w-2.5 h-2.5 border-b-2 border-r-2 border-cyan-neon/80" />
          {/* waveform visualizer */}
          <div className="absolute inset-x-2 bottom-1.5 flex items-end gap-[2px] h-6 opacity-80">
            {Array.from({ length: 28 }).map((_, i) => (
              <span key={i} className="flex-1 bg-white/60 rounded-sm animate-spark"
                style={{ height: `${20 + 70 * Math.abs(Math.sin(i * 0.9))}%`, animationDelay: `${i * 0.05}s` }} />
            ))}
          </div>
        </div>
        <div className="text-[11px] text-white font-bold mt-1.5 truncate">X TOUT DONNER (Jr Stit Ma)</div>
        <div className="text-[9px] text-hud-dim">Gostira</div>
        <div className="relative h-1 bg-[#0a2230] rounded-full my-2">
          <div className="absolute inset-y-0 left-0 w-[32%] bg-cyan-neon rounded-full shadow-glow" />
          <div className="absolute top-1/2 left-[32%] w-2.5 h-2.5 rounded-full bg-white -translate-x-1/2 -translate-y-1/2 shadow-glow" />
        </div>
        <div className="flex justify-between text-[8px] text-hud-dim"><span>1:12</span><span>3:48</span></div>
        <div className="flex items-center gap-2 mt-1.5">
          <span className="text-[8px] text-cyan-neon">VOL</span>
          <input type="range" min="0" max="100" value={vol} onChange={(e) => setVol(+e.target.value)}
            className="flex-1 accent-cyan-neon h-1" />
          <span className="text-[8px] text-hud-dim w-7 text-right">{vol}%</span>
        </div>
        <div className="flex gap-1.5 mt-2">
          <button className="flex-1 h-7 rounded-md border border-hud-border2 bg-[rgba(8,16,28,.55)] text-hud-txt hover:text-cyan-neon hover:border-cyan-neon grid place-items-center">
            <SkipBack className="w-4 h-4" />
          </button>
          <button onClick={() => setPlaying((v) => !v)}
            className="flex-1 h-7 rounded-md border border-cyan-neon bg-cyan-neon/20 text-cyan-neon grid place-items-center">
            {playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4" />}
          </button>
          <button className="flex-1 h-7 rounded-md border border-hud-border2 bg-[rgba(8,16,28,.55)] text-hud-txt hover:text-cyan-neon hover:border-cyan-neon grid place-items-center">
            <SkipForward className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* bottom dock */}
      <div className="grid grid-cols-3 gap-1.5 text-center text-[8px] leading-tight">
        <div className="rounded border border-white/10 bg-[rgba(8,16,28,.55)] py-1.5 text-emerald-400">AI CORE<br /><b className="text-[9px]">ACTIVE</b></div>
        <div className="rounded border border-white/10 bg-[rgba(8,16,28,.55)] py-1.5">SYSTEM<br /><b className="text-[9px] text-white">LOCAL</b></div>
        <div className="rounded border border-white/10 bg-[rgba(8,16,28,.55)] py-1.5 text-cyan-neon">MODEL<br /><b className="text-[9px]">2.1-FLASH</b></div>
      </div>
    </div>
  )
}
