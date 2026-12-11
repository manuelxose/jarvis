import path from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, 'src'),
    },
  },
  build: {
    rollupOptions: {
      // One entry per kind of window: the Command Center (index.html, default), the companion
      // overlay (overlay.html) and detached module windows and the HUD (panel.html?module=<id>).
      input: {
        main: path.resolve(import.meta.dirname, 'index.html'),
        overlay: path.resolve(import.meta.dirname, 'overlay.html'),
        panel: path.resolve(import.meta.dirname, 'panel.html'),
        'visual-core-fixtures': path.resolve(import.meta.dirname, 'visual-core-fixtures.html'),
      },
    },
  },
})
