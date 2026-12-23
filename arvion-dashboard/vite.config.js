import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// base: './' so the built bundle also works when opened via file:// (preview/screenshots)
export default defineConfig({
  plugins: [react()],
  base: './',
})
