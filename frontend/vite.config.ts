import { fileURLToPath, URL } from 'node:url'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Порт 5180 — PUBLIC_URL из .env. API в разработке — `verdict api` на 8000:
// прокси убирает CORS и держит cookie сессии на одном адресе с фронтом.
const API = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5180,
    strictPort: true,
    proxy: {
      '/api': API,
      '/health': API,
      '/ready': API,
    },
  },
})
