import { execFile, spawn } from 'node:child_process'
import { promisify } from 'node:util'

import { WORKER_ENV } from '../playwright.config.ts'
import { DATABASE_URL, stopWorker } from './helpers.ts'

const run = promisify(execFile)

/**
 * Схема накатывается до запуска API (в CI база свежая), затем поднимается воркер:
 * письма уходят только из него, а порта, которого мог бы ждать Playwright, у него нет.
 */
export default async function globalSetup(): Promise<void> {
  await run('uv', ['run', 'alembic', 'upgrade', 'head'], {
    cwd: '../backend',
    env: { ...process.env, DATABASE_URL, PYTHONUTF8: '1' },
    windowsHide: true,
  })

  const worker = spawn('uv', ['run', '--project', '../backend', 'verdict', 'worker'], {
    env: { ...process.env, ...WORKER_ENV },
    stdio: 'inherit',
    windowsHide: true,
  })
  worker.on('error', (error) => {
    throw error
  })
  process.env.E2E_WORKER_PID = String(worker.pid)
  // Воркер не отвечает по HTTP: даём ему подняться и убеждаемся, что не упал сразу.
  await new Promise((resolve) => setTimeout(resolve, 3000))
  if (worker.exitCode !== null) throw new Error(`воркер упал: код ${worker.exitCode}`)
  process.on('exit', () => void stopWorker())
}
