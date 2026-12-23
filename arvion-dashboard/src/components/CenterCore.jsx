import { motion } from 'framer-motion'
import { Mic, MicOff } from 'lucide-react'
import ReactorCanvas from './ReactorCanvas.jsx'

export default function CenterCore({ micMuted }) {
  return (
    <div className="relative rounded-md border border-white/10 overflow-hidden bg-[#02060c]">
      <ReactorCanvas />

      {/* corner brackets */}
      <span className="absolute top-2 left-2 w-7 h-7 border-t-2 border-l-2 border-cyan-neon/60" />
      <span className="absolute top-2 right-2 w-7 h-7 border-t-2 border-r-2 border-cyan-neon/60" />
      <span className="absolute bottom-2 left-2 w-7 h-7 border-b-2 border-l-2 border-cyan-neon/60" />
      <span className="absolute bottom-2 right-2 w-7 h-7 border-b-2 border-r-2 border-cyan-neon/60" />

      {/* sub-badge */}
      <div className="absolute inset-x-0 bottom-9 flex flex-col items-center gap-2 pointer-events-none">
        <div className="text-[15px] tracking-[0.5em] text-cyan-100/80 text-glow">J.A.R.V.I.S.</div>
        <motion.div
          animate={{ opacity: [0.6, 1, 0.6] }}
          transition={{ duration: 2.2, repeat: Infinity }}
          className={
            'flex items-center gap-2 text-[10px] tracking-wider px-3 py-1 rounded-full border ' +
            (micMuted
              ? 'text-plasma border-plasma/40 bg-plasma-dark/30'
              : 'text-emerald-400 border-emerald-700/50 bg-emerald-900/25')
          }
        >
          {micMuted ? <MicOff className="w-3 h-3" /> : <Mic className="w-3 h-3" />}
          {micMuted ? 'MIC MUTED' : 'MIC ACTIVE'}
          {/* mini frequency wave */}
          <span className="flex items-end gap-[2px] h-3 ml-1">
            {[6, 10, 5, 12, 7, 9].map((h, i) => (
              <motion.span
                key={i}
                className="w-[2px] rounded-sm bg-current"
                animate={{ height: [h * 0.4, h, h * 0.5] }}
                transition={{ duration: 0.9, repeat: Infinity, delay: i * 0.12 }}
                style={{ height: h }}
              />
            ))}
          </span>
        </motion.div>
      </div>
    </div>
  )
}
