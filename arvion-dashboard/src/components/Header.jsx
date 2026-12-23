import { useState, useEffect } from 'react'
import { Hexagon, Wifi } from 'lucide-react'

const p = (n) => String(n).padStart(2, '0')
const DAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT']
const MON = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']

export default function Header() {
  const [now, setNow] = useState(new Date())
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  const clock = `${p(now.getHours())}:${p(now.getMinutes())}:${p(now.getSeconds())}`
  const date = `${DAYS[now.getDay()]} ${p(now.getDate())} ${MON[now.getMonth()]} ${now.getFullYear()}`

  return (
    <header className="col-span-3 relative flex items-center justify-between rounded-md border border-white/10 bg-[rgba(8,16,28,.55)] backdrop-blur-md px-5">
      <span className="absolute -top-px -left-px w-4 h-4 border-t-2 border-l-2 border-cyan-neon rounded-tl-md" />
      <span className="absolute -top-px -right-px w-4 h-4 border-t-2 border-r-2 border-cyan-neon rounded-tr-md" />

      {/* left */}
      <div className="flex items-center gap-3">
        <Hexagon className="w-5 h-5 text-cyan-neon drop-shadow-[0_0_6px_rgba(0,229,255,.7)]" />
        <span className="text-[19px] font-bold tracking-[0.14em] text-cyan-neon text-glow">ARVION</span>
        <span className="text-[10px] tracking-[0.14em] text-emerald-400 border border-emerald-700/60 bg-emerald-900/20 px-2.5 py-[3px] rounded-full">
          [ SYSTEM: ONLINE ]
        </span>
      </div>

      {/* center */}
      <div className="text-center">
        <div className="text-[21px] font-bold tracking-[0.34em] text-cyan-neon text-glow">[ J.A.R.V.I.S. ]</div>
        <div className="text-[9.5px] tracking-[0.18em] text-hud-dim">
          JUST A RATHER VERY INTELLIGENT SYSTEM // ARVION AI CORE v4.2
        </div>
      </div>

      {/* right */}
      <div className="text-right">
        <div className="text-[19px] font-bold tracking-[0.08em] text-cyan-neon text-glow">{clock}</div>
        <div className="text-[9.5px] tracking-[0.12em] text-hud-dim">{date}</div>
        <div className="flex items-center justify-end gap-1 text-[9.5px] tracking-[0.12em] text-emerald-500">
          <Wifi className="w-3 h-3" /> [ SECURE LINK // 242 ms ]
        </div>
      </div>
    </header>
  )
}
