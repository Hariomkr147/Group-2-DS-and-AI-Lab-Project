import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: '127.0.0.1', port: 5173,
    proxy: { '/v1': 'http://127.0.0.1:' + (loadEnv(mode, '.', 'TUTOR_API_PORT').TUTOR_API_PORT || '8041') },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('/node_modules/katex/')) return 'equations'
          if (id.includes('/node_modules/react-dom/')) return 'react-dom'
        },
      },
    },
  },
}))
