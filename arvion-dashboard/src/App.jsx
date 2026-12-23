import { useState, useEffect, useCallback } from 'react'
import Header from './components/Header.jsx'
import LeftPanel from './components/LeftPanel.jsx'
import CenterCore from './components/CenterCore.jsx'
import RightPanel from './components/RightPanel.jsx'

const clamp = (v) => Math.max(0, Math.min(100, v))
const stamp = () => {
  const d = new Date(), p = (n) => String(n).padStart(2, '0')
  return `[${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}]`
}

export default function App() {
  const [logs, setLogs] = useState([])
  const [chat, setChat] = useState([
    { role: 'user', text: 'ARVION, run system diagnostic and prepare flight dashboard.' },
    { role: 'ai', text: 'Diagnostics complete, sir. CPU at 28%, systems stable. Flight dashboard initialized on secondary display.' },
  ])
  const [micMuted, setMicMuted] = useState(true)
  const [metrics, setMetrics] = useState({ cpu: 28, mem: 75, gpu: 42, tmp: 54, net: 16, uptime: 11294 })

  const addLog = useCallback((msg) => {
    setLogs((l) => [...l, { ts: stamp(), msg }].slice(-40))
  }, [])

  // seed the activity log on boot
  useEffect(() => {
    const seed = [
      'SYS: J.A.R.V.I.S. online.',
      'SYS: Microphone muted.',
      'SYS: Network encryption handshake successful.',
      'SYS: Ready for automation sequence...',
    ]
    const ids = seed.map((m, i) => setTimeout(() => addLog(m), 300 + i * 320))
    return () => ids.forEach(clearTimeout)
  }, [addLog])

  // live telemetry + uptime
  useEffect(() => {
    const t = setInterval(() => setMetrics((m) => ({
      ...m,
      cpu: clamp(m.cpu + (Math.random() - 0.5) * 14),
      mem: clamp(m.mem + (Math.random() - 0.5) * 6),
      gpu: clamp(m.gpu + (Math.random() - 0.5) * 18),
      net: Math.round(4 + Math.random() * 40),
    })), 1100)
    const u = setInterval(() => setMetrics((m) => ({ ...m, uptime: m.uptime + 1 })), 1000)
    return () => { clearInterval(t); clearInterval(u) }
  }, [])

  const runMacro = useCallback((macro) => addLog(macro.log), [addLog])

  const sendCommand = useCallback((text) => {
    setChat((c) => [...c, { role: 'user', text }])
    addLog('YOU: ' + text)
    setTimeout(() => setChat((c) => [...c, {
      role: 'ai',
      text: `Acknowledged, sir. Executing “${text}” — systems stable, standing by.`,
    }]), 550)
  }, [addLog])

  const toggleMic = useCallback(() => {
    setMicMuted((v) => {
      addLog('SYS: Microphone ' + (v ? 'active.' : 'muted.'))
      return !v
    })
  }, [addLog])

  return (
    <div className="h-screen w-screen grid grid-cols-[300px_minmax(0,1fr)_340px] grid-rows-[56px_minmax(0,1fr)] gap-2.5 p-2.5">
      <Header />
      <LeftPanel metrics={metrics} onMacro={runMacro} />
      <CenterCore micMuted={micMuted} />
      <RightPanel
        logs={logs}
        chat={chat}
        micMuted={micMuted}
        onSend={sendCommand}
        onToggleMic={toggleMic}
        onUpload={(name) => addLog('FILE: ' + name + ' loaded.')}
      />
      {/* vignette + scanlines */}
      <div className="pointer-events-none fixed inset-0 z-50 shadow-[inset_0_0_260px_70px_rgba(0,0,0,.8)]" />
      <div
        className="pointer-events-none fixed inset-0 z-50 opacity-50"
        style={{ background: 'repeating-linear-gradient(0deg,rgba(0,0,0,0) 0 2px,rgba(0,0,0,.14) 2px 3px)' }}
      />
    </div>
  )
}
