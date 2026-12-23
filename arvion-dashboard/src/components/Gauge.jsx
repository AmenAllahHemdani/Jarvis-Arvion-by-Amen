const R = 32
const CIRC = 2 * Math.PI * R

export default function Gauge({ label, value, display, sub, color = '#00E5FF' }) {
  const v = Math.max(0, Math.min(100, value))
  const col = v > 85 ? '#FF3355' : v > 65 ? '#FF9F00' : color
  const offset = CIRC * (1 - v / 100)

  return (
    <div className="relative aspect-square w-full max-w-[112px] mx-auto">
      <svg viewBox="0 0 80 80" className="w-full h-full -rotate-90">
        {/* tick ring */}
        {Array.from({ length: 40 }).map((_, i) => {
          const a = (i / 40) * 2 * Math.PI
          const outer = 38
          const inner = i % 5 === 0 ? 33.5 : 35.5
          return (
            <line
              key={i}
              x1={40 + Math.cos(a) * outer} y1={40 + Math.sin(a) * outer}
              x2={40 + Math.cos(a) * inner} y2={40 + Math.sin(a) * inner}
              stroke="rgba(26,107,134,.5)" strokeWidth={i % 5 === 0 ? 1 : 0.5}
            />
          )
        })}
        <circle cx="40" cy="40" r={R} fill="none" stroke="rgba(26,92,122,.22)" strokeWidth="6" />
        <circle
          cx="40" cy="40" r={R} fill="none" stroke={col} strokeWidth="6" strokeLinecap="round"
          strokeDasharray={CIRC} strokeDashoffset={offset}
          style={{ transition: 'stroke-dashoffset .5s ease, stroke .4s ease', filter: `drop-shadow(0 0 4px ${col})` }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="text-[9px] text-hud-dim tracking-wider">{label}</span>
        <span className="text-[18px] font-bold leading-none" style={{ color: col }}>{display}</span>
        <span className="text-[7.5px] text-hud-dim tracking-wide mt-0.5">{sub}</span>
      </div>
    </div>
  )
}
