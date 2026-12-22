import { fileURLToPath } from 'node:url'

import { defineConfig, devices } from '@playwright/test'

// Сквозные сценарии (ТЗ 15.1, уровень 7): продукт поднимается целиком — API,
// воркер очереди и собранный фронт, письма ловит Mailpit. Порты отличаются от
// dev-стека, чтобы прогон не мешал запущенному `make up`.
const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 4180)
const API_PORT = Number(process.env.E2E_API_PORT ?? 8180)
const BASE_URL = `http://127.0.0.1:${WEB_PORT}`

const DATABASE_URL =
  process.env.E2E_DATABASE_URL ??
  process.env.TEST_DATABASE_URL ??
  'postgresql://verdict:verdict@127.0.0.1:5432/verdict'

// Ссылки в письмах ведут на тот же адрес, по которому ходит браузер теста.
const backendEnv = {
  DATABASE_URL,
  PUBLIC_URL: BASE_URL,
  MAIL_BACKEND: 'smtp',
  SMTP_HOST: process.env.E2E_SMTP_HOST ?? '127.0.0.1',
  SMTP_PORT: process.env.E2E_SMTP_PORT ?? '1025',
  SMTP_FROM: process.env.E2E_SMTP_FROM ?? 'verdict@example.com',
  SECRET_KEY: process.env.E2E_SECRET_KEY ?? 'e2e secret key for local runs only',
  // Ключ шифрования секретов подключений: синтетический, только для прогонов.
  ENCRYPTION_KEYS:
    process.env.E2E_ENCRYPTION_KEYS ?? 'dmVyZGljdC1lMmUtZW5jcnlwdGlvbi1rZXktMDAwMDE=',
  // Модель в сквозном прогоне — записанная: прогон идёт одинаково, бесплатно и
  // без сети, а цикл агента, инструменты и очередь работают по-настоящему.
  LLM_PROVIDER: 'fake',
  LLM_MODEL: 'e2e-model',
  // Каталог: по записи на стадию — design.json, analysis.json и findings.json
  // (агент объясняет вопросы конвейера по данным).
  LLM_RECORDING: fileURLToPath(new URL('./e2e/llm/', import.meta.url)),
  LOG_LEVEL: 'WARNING',
  PYTHONUTF8: '1',
}

const backend = (...args: string[]) =>
  ['uv', 'run', '--project', '../backend', 'verdict', ...args].join(' ')

// Воркер поднимает global-setup: у него нет HTTP-порта, которого ждал бы Playwright.
export const WORKER_ENV = backendEnv

export default defineConfig({
  testDir: './e2e',
  // Сценарий один и длинный: шаги идут по порядку и делят состояние компании.
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [['github'], ['list']] : [['list']],
  use: {
    baseURL: BASE_URL,
    locale: 'ru-RU',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: devices['Desktop Chrome'] }],
  globalSetup: './e2e/global-setup.ts',
  globalTeardown: './e2e/global-teardown.ts',
  webServer: [
    {
      command: backend('api', '--host', '127.0.0.1', '--port', String(API_PORT)),
      // /health, а не /ready: миграции накатывает global-setup, который
      // Playwright запускает уже после серверов.
      url: `http://127.0.0.1:${API_PORT}/health`,
      env: backendEnv,
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'pipe',
      stderr: 'pipe',
    },
    {
      // --host: без него превью слушает только IPv6, а тест ходит на 127.0.0.1.
      command: `pnpm exec vite preview --host 127.0.0.1 --port ${WEB_PORT} --strictPort`,
      url: BASE_URL,
      env: { VERDICT_API_URL: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
})
