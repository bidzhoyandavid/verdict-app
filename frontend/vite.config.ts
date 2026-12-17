import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Порт 5180 — PUBLIC_URL из .env. Прокси убирает CORS и держит cookie сессии на
// одном адресе с фронтом. Локально API — `verdict api` на 8000; в compose — сервис api.
const API = process.env.VERDICT_API_URL ?? 'http://127.0.0.1:8000'

// В Docker на Windows события файлов с диска хоста в контейнер не доходят — только опрос.
const POLL = process.env.VITE_WATCH_POLLING === 'true'

const PROXY = {
  '/api': API,
  '/health': API,
  '/ready': API,
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5180,
    strictPort: true,
    watch: POLL ? { usePolling: true, interval: 300 } : undefined,
    proxy: PROXY,
  },
  // Сквозные тесты ходят в собранный фронт: превью проксирует API так же, как dev.
  preview: {
    port: 4180,
    strictPort: true,
    proxy: PROXY,
  },
})
