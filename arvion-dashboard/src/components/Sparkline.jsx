import { useState, useEffect } from 'react'

export default function Sparkline({ color = '#00ff9c', height = 26 }) {
  const [d, setD] = useState(() => Array(40).fill(0.5))
  useEffect(() => {
    const id = setInterval(() => {
      setD((p) => [...p.slice(1), Math.max(0.05, Math.min(0.95, 0.5 + (Math.random() - 0.5) * 0.85))])
    }, 180)
    return () => clearInterval(id)
  }, [])

  const pts = d
    .map((v, i) => `${((i / (d.length - 1)) * 100).toFixed(1)},${(height - v * height * 0.8 - height * 0.1).toFixed(1)}`)
    .join(' ')

  return (
    <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" className="w-full" style={{ height }}>
      <polyline points={pts} fill="none" stroke={color} strokeWidth="1.3"
        style={{ filter: `drop-shadow(0 0 4px ${color})` }} />
    </svg>
  )
}
