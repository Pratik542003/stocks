import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// The dev server proxies /api and /ws to the FastAPI backend, so the browser talks to one origin
// and no CORS setup is needed during development. Override the target with VITE_DEV_PROXY_TARGET.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const target = env.VITE_DEV_PROXY_TARGET || 'http://127.0.0.1:8000'
  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': { target, changeOrigin: true },
        '/ws': { target, ws: true, changeOrigin: false },
      },
    },
    build: {
      chunkSizeWarningLimit: 700,
      rollupOptions: {
        output: {
          // Charts are the heavy part; keeping them (and their d3 dependencies) in one chunk lets the
          // pages without charts load quickly and lets the browser cache the library across deploys.
          manualChunks(id: string) {
            if (!id.includes('node_modules')) return undefined
            if (/node_modules\/(recharts|d3-|victory-vendor|internmap|decimal\.js-light|es-toolkit|immer|reselect|redux|@reduxjs)/.test(id)) return 'charts'
            if (/node_modules\/(react|react-dom|react-router|react-router-dom|scheduler|@tanstack|axios)\//.test(id)) return 'vendor'
            return undefined
          },
        },
      },
    },
  }
})
