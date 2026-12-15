import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { copyFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const copyThirdPartyNotices = () => ({
  name: 'copy-third-party-notices',
  closeBundle() {
    copyFileSync(
      fileURLToPath(new URL('./THIRD_PARTY_NOTICES.md', import.meta.url)),
      fileURLToPath(new URL('./dist/THIRD_PARTY_NOTICES.md', import.meta.url)),
    )
  },
})

export default defineConfig({
  plugins: [react(), copyThirdPartyNotices()],
  server: {
    port: 5173,
    host: '127.0.0.1',
    proxy: {
      '/api': 'http://127.0.0.1:8787',
      '/scene-assets': 'http://127.0.0.1:8787',
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks: {
          three: ['three'],
          react: ['react', 'react-dom', 'react-router-dom'],
        },
      },
    },
  },
})
