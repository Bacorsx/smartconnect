import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Django sirve la app desde /app/ y sus archivos desde /static/app/.
export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === 'build' ? '/static/app/' : '/app/',
  build: { outDir: '../smartconnect/static/app', emptyOutDir: true, assetsInlineLimit: 0 },
  // En desarrollo, las llamadas a la API van al servidor de Django.
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
}))
