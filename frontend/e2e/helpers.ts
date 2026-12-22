import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

import type { Browser, BrowserContext, Page } from '@playwright/test'

const run = promisify(execFile)

const MAILPIT = process.env.E2E_MAILPIT_URL ?? 'http://127.0.0.1:8025'

export const DATABASE_URL =
  process.env.E2E_DATABASE_URL ??
  process.env.TEST_DATABASE_URL ??
  'postgresql://verdict:verdict@127.0.0.1:5432/verdict'

export const PASSWORD = 'kofe7 plain words make one passphrase'

/** Один прогон — свои почты и название компании: база между прогонами не чистится. */
export const RUN = `e2e${Date.now().toString(36)}`

export function address(who: string): string {
  return `${who}.${RUN}@example.test`
}

/** Команда `verdict` из бэкенда: тем же путём, что и у администратора Verdict. */
export async function verdict(...args: string[]): Promise<string> {
  const { stdout } = await run('uv', ['run', '--project', '../backend', 'verdict', ...args], {
    env: { ...process.env, DATABASE_URL, PYTHONUTF8: '1' },
    windowsHide: true,
  })
  return stdout
}

interface Letter {
  subject: string
  text: string
  to: string
}

async function mailpit<T>(path: string): Promise<T> {
  const response = await fetch(`${MAILPIT}${path}`)
  if (!response.ok) throw new Error(`Mailpit ${path}: ${response.status}`)
  return (await response.json()) as T
}

/**
 * Ждёт письмо на адрес: воркер отправляет его не мгновенно, поэтому опрашиваем.
 * Берём самое свежее — так «отправить повторно» видно как новое письмо. `subject` —
 * начало темы: на проверке дизайна одному человеку приходит несколько писем подряд.
 */
export async function lastLetter(to: string, { after = 0, subject = '' } = {}): Promise<Letter> {
  const deadline = Date.now() + 30_000
  for (;;) {
    const found = await mailpit<{ messages: { ID: string; Created: string; Subject: string }[] }>(
      `/api/v1/search?query=${encodeURIComponent(`to:${to}`)}&limit=20`,
    )
    const fresh = found.messages.filter(
      (message) => Date.parse(message.Created) >= after && message.Subject.startsWith(subject),
    )
    if (fresh.length > 0) {
      const message = await mailpit<{ Subject: string; Text: string }>(
        `/api/v1/message/${fresh[0]!.ID}`,
      )
      return { subject: message.Subject, text: message.Text, to }
    }
    if (Date.now() > deadline) throw new Error(`письмо «${subject}» на ${to} не пришло за 30 с`)
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
}

/** Ссылка из письма: токен приходит во фрагменте, поэтому берём её целиком. */
export function linkFrom(letter: Letter, path: string): string {
  const match = letter.text.match(new RegExp(`https?://\\S*${path}#token=[\\w.\\-]+`))
  if (!match) throw new Error(`в письме «${letter.subject}» нет ссылки на ${path}`)
  return match[0]
}

/** Путь с фрагментом — то, что отдаётся page.goto на baseURL теста. */
export function pathFrom(letter: Letter, path: string): string {
  const url = new URL(linkFrom(letter, path))
  return `${url.pathname}${url.hash}`
}

/** Воркер — дерево процессов (uv → python), поэтому гасим его вместе с детьми. */
export async function stopWorker(): Promise<void> {
  const pid = Number(process.env.E2E_WORKER_PID ?? 0)
  if (!pid) return
  delete process.env.E2E_WORKER_PID
  if (process.platform === 'win32') {
    await run('taskkill', ['/pid', String(pid), '/t', '/f'], { windowsHide: true }).catch(
      () => null,
    )
  } else {
    try {
      process.kill(pid, 'SIGTERM')
    } catch {
      // процесс уже завершился
    }
  }
}

/** Демо-витрина клиента: её поднимает тот же compose, что и базу Verdict. */
export const WAREHOUSE = {
  host: process.env.E2E_WAREHOUSE_PG_HOST ?? '127.0.0.1',
  port: process.env.E2E_WAREHOUSE_PG_PORT ?? '5436',
  database: 'shop',
  username: 'verdict_ro',
  // Пароль демо-роли из backend/tests/warehouse_demo/postgres: синтетический.
  secret: 'demo read only 42',
}

// Страницы, открытые тестом сверх фикстуры `page`: Playwright их сам не закрывает,
// и за длинный прогон браузеры съедали память машины — у API на argon2 её не
// оставалось (вход отвечал «неверный пароль», приглашение — 500).
const opened: BrowserContext[] = []

/** Новая страница в своём контексте — закроется в `closeOpened` после теста. */
export async function openPage(browser: Browser): Promise<Page> {
  const context = await browser.newContext()
  opened.push(context)
  return context.newPage()
}

export async function closeOpened(): Promise<void> {
  await Promise.all(opened.splice(0).map((context) => context.close()))
}
