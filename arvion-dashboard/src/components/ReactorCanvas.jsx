import { useRef, useEffect } from 'react'

// Plasma / nebula reactor core with a wireframe globe, blue particle nodes,
// crimson + cyan telemetry rings, degree markers and a radar sweep.
export default function ReactorCanvas() {
  const ref = useRef(null)

  useEffect(() => {
    const cv = ref.current
    const ctx = cv.getContext('2d')
    const dpr = Math.min(2, window.devicePixelRatio || 1)
    let W = 0, H = 0, cx = 0, cy = 0, R = 1, t = 0, raf = 0

    const P = []
    const N = 120
    const spawn = (p) => {
      p.a = Math.random() * 6.283
      p.r = Math.random() * R * 0.18
      p.va = (Math.random() - 0.5) * 0.015 + 0.004
      p.vr = R * (0.0016 + Math.random() * 0.0042)
      p.life = 0
      p.max = 60 + Math.random() * 90
      p.sz = R * (0.03 + Math.random() * 0.06)
    }

    const resize = () => {
      const rect = cv.getBoundingClientRect()
      W = rect.width; H = rect.height
      cv.width = Math.max(2, W * dpr); cv.height = Math.max(2, H * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      cx = W / 2; cy = H / 2; R = Math.min(W, H) * 0.26
    }
    resize()
    for (let i = 0; i < N; i++) { P.push({}); spawn(P[i]) }
    const ro = new ResizeObserver(resize); ro.observe(cv)

    const frame = () => {
      t++
      ctx.globalCompositeOperation = 'source-over'
      ctx.fillStyle = 'rgba(2,6,12,0.22)'; ctx.fillRect(0, 0, W, H)

      // ---- additive plasma ----
      ctx.globalCompositeOperation = 'lighter'
      const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.15)
      cg.addColorStop(0, 'rgba(255,255,255,.9)'); cg.addColorStop(0.12, 'rgba(255,220,230,.7)')
      cg.addColorStop(0.34, 'rgba(255,70,110,.38)'); cg.addColorStop(0.7, 'rgba(190,24,64,.15)')
      cg.addColorStop(1, 'rgba(120,10,40,0)')
      ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, R * 1.15, 0, 7); ctx.fill()

      for (let i = 0; i < N; i++) {
        const p = P[i]; p.a += p.va; p.r += p.vr; p.life++
        if (p.life > p.max || p.r > R * 1.05) { spawn(p); continue }
        const x = cx + Math.cos(p.a) * p.r, y = cy + Math.sin(p.a) * p.r
        const k = 1 - p.life / p.max, tr = p.r / R, al = 0.05 + 0.18 * k
        const g = ctx.createRadialGradient(x, y, 0, x, y, p.sz)
        g.addColorStop(0, `rgba(255,${(235 - 170 * tr) | 0},${(210 - 150 * tr) | 0},${al})`)
        g.addColorStop(1, 'rgba(255,120,150,0)')
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, p.sz, 0, 7); ctx.fill()
      }
      for (let w = 0; w < 20; w++) {
        const a0 = (w / 20) * 6.283 + t * 0.004
        const fl = 0.5 + 0.5 * Math.sin(w * 2.3 + t * 0.07), r2 = R * (0.5 + 0.6 * fl)
        ctx.strokeStyle = `rgba(255,170,190,${0.1 + 0.22 * fl})`; ctx.lineWidth = 1.3
        ctx.beginPath(); ctx.moveTo(cx, cy)
        ctx.quadraticCurveTo(cx + Math.cos(a0 + 0.3) * r2 * 0.55, cy + Math.sin(a0 + 0.3) * r2 * 0.55,
          cx + Math.cos(a0) * r2, cy + Math.sin(a0) * r2)
        ctx.stroke()
      }

      // ---- wireframe globe ----
      ctx.globalCompositeOperation = 'source-over'
      const rot = t * 0.006, grid = 'rgba(255,210,222,'
      for (let f = -0.8; f <= 0.8; f += 0.2) {
        const rw = R * Math.sqrt(Math.max(0, 1 - f * f))
        ctx.strokeStyle = grid + (Math.abs(f) < 0.01 ? 0.42 : 0.26) + ')'; ctx.lineWidth = 1
        ctx.beginPath(); ctx.ellipse(cx, cy + R * f, rw, rw * 0.26, 0, 0, 7); ctx.stroke()
      }
      for (let m = 0; m < 6; m++) {
        const ang = (m / 6) * Math.PI + rot, rx = Math.abs(R * Math.cos(ang))
        ctx.strokeStyle = grid + (0.18 + 0.22 * Math.abs(Math.cos(ang))) + ')'
        ctx.beginPath(); ctx.ellipse(cx, cy, rx, R, 0, 0, 7); ctx.stroke()
      }
      ctx.strokeStyle = grid + '.5)'; ctx.lineWidth = 1.2
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, 7); ctx.stroke()
      for (let f2 = -0.7; f2 <= 0.7; f2 += 0.35) {
        const rw2 = R * Math.sqrt(Math.max(0, 1 - f2 * f2))
        for (let mi = 0; mi < 4; mi++) {
          const an = mi * 1.5708 + rot * 1.3
          const nx = cx + rw2 * Math.cos(an), ny = cy + R * f2 + rw2 * Math.sin(an) * 0.26
          const dp = 0.5 + 0.5 * Math.sin(an)
          ctx.fillStyle = `rgba(90,170,255,${0.35 + 0.5 * dp})`
          ctx.beginPath(); ctx.arc(nx, ny, 2.4, 0, 7); ctx.fill()
        }
      }

      // ---- outer cyan telemetry ring + degree markers ----
      ctx.strokeStyle = 'rgba(0,229,255,.32)'; ctx.lineWidth = 1.3
      ctx.beginPath(); ctx.arc(cx, cy, R * 2.3, 0, 7); ctx.stroke()
      ctx.beginPath(); ctx.arc(cx, cy, R * 1.95, 0, 7); ctx.stroke()
      ctx.fillStyle = 'rgba(0,229,255,.55)'; ctx.font = '9px monospace'; ctx.textAlign = 'center'
      for (let d = 0; d < 360; d += 30) {
        const ra = (d * Math.PI) / 180 - Math.PI / 2
        ctx.strokeStyle = 'rgba(0,229,255,.4)'; ctx.beginPath()
        ctx.moveTo(cx + Math.cos(ra) * R * 2.3, cy + Math.sin(ra) * R * 2.3)
        ctx.lineTo(cx + Math.cos(ra) * R * 2.2, cy + Math.sin(ra) * R * 2.2); ctx.stroke()
        ctx.fillText(('00' + d).slice(-3), cx + Math.cos(ra) * R * 2.12, cy + Math.sin(ra) * R * 2.12 + 3)
      }
      // radar sweep
      ctx.globalCompositeOperation = 'lighter'
      ctx.strokeStyle = 'rgba(0,229,255,.5)'; ctx.lineWidth = 2
      ctx.beginPath(); ctx.arc(cx, cy, R * 1.95, t * 0.02, t * 0.02 + 0.7); ctx.stroke()
      // crimson rings
      ;[1.35, 1.62].forEach((mm, idx) => {
        ctx.strokeStyle = `rgba(255,40,86,${idx === 0 ? 0.55 : 0.3})`
        ctx.lineWidth = idx === 0 ? 2.2 : 1.4
        ctx.beginPath(); ctx.arc(cx, cy, R * mm, 0, 7); ctx.stroke()
      })
      // white-hot nucleus
      const np = R * (0.12 + 0.015 * Math.sin(t * 0.08))
      const ng = ctx.createRadialGradient(cx, cy, 0, cx, cy, np * 2.4)
      ng.addColorStop(0, 'rgba(255,255,255,.95)'); ng.addColorStop(0.5, 'rgba(255,210,225,.5)')
      ng.addColorStop(1, 'rgba(255,120,150,0)')
      ctx.fillStyle = ng; ctx.beginPath(); ctx.arc(cx, cy, np * 2.4, 0, 7); ctx.fill()

      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => { cancelAnimationFrame(raf); ro.disconnect() }
  }, [])

  return <canvas ref={ref} className="absolute inset-0 w-full h-full" />
}
