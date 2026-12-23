/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: { 900: '#03070D', 800: '#050E1A', 700: '#081222' },
        cyan:   { neon: '#00E5FF', bright: '#00D2FF' },
        eblue:  { DEFAULT: '#105599', bright: '#0077FF' },
        amber:  { warn: '#FF7A00', bright: '#FF9F00' },
        plasma: { DEFAULT: '#FF1E56', light: '#FF4575', dark: '#990022' },
        hud:    { border: '#0e3545', border2: '#1a6b86', dim: '#3f7f90', txt: '#9fe9f5' },
      },
      fontFamily: {
        mono: ['"SFMono-Regular"', 'Consolas', '"Liberation Mono"', 'Menlo', '"Courier New"', 'monospace'],
      },
      boxShadow: {
        glow: '0 0 10px rgba(0,229,255,.5)',
        'glow-amber': '0 0 10px rgba(255,159,0,.5)',
        'glow-plasma': '0 0 14px rgba(255,30,86,.55)',
      },
      keyframes: {
        spark: { '0%,100%': { opacity: '.35' }, '50%': { opacity: '1' } },
        float: { '0%,100%': { transform: 'translateY(0)' }, '50%': { transform: 'translateY(-2px)' } },
      },
      animation: {
        'spin-slow': 'spin 28s linear infinite',
        'spin-rev': 'spin 36s linear infinite reverse',
        'spin-med': 'spin 18s linear infinite',
        spark: 'spark 2.4s ease-in-out infinite',
      },
    },
  },
  plugins: [],
}
