import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useMe } from '@/api/auth'
import {
  type ChatMessage,
  useChat,
  useChatStream,
  useRefreshAfterTools,
  useSendMessage,
} from '@/api/chat'
import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import { Markdown } from '@/components/Markdown'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

import { Proposal, proposalOf } from './Proposal'

/**
 * Сообщения инструментов в чате не показываем: это работа, а не разговор.
 * Туда же — слова ассистента рядом с вызовом инструмента («сейчас посмотрю…»).
 * Исключение — предложенная правка плана: её применяет сам аналитик. Событие
 * конвейера (что нашёл код) — повод заговорить для модели; человек видит ответ.
 */
function visible(message: ChatMessage): boolean {
  if (message.role === 'assistant') return !callsTools(message)
  return message.role === 'user' || proposalOf(message) !== null
}

/** Дольше шаг не длится: молчание значит, что он оборвался, и ждать нечего. */
const STEP_TIMEOUT_MS = 5 * 60 * 1000

/** Ход за ассистентом: последней была реплика человека, событие или инструмент. */
function awaitsAssistant(last: ChatMessage | undefined): boolean {
  if (!last) return false
  return last.role !== 'assistant' || callsTools(last)
}

function callsTools(message: ChatMessage): boolean {
  const calls = message.context.tool_calls
  return Array.isArray(calls) && calls.length > 0
}

function useOverdue(since: string | null): boolean {
  const [overdueFor, setOverdueFor] = useState<string | null>(null)
  useEffect(() => {
    if (since === null) return
    const left = new Date(since).getTime() + STEP_TIMEOUT_MS - Date.now()
    const timer = setTimeout(() => setOverdueFor(since), Math.max(left, 0))
    return () => clearTimeout(timer)
  }, [since])
  return since !== null && overdueFor === since
}

/** S8, S9. Чат с ассистентом: ответ приходит потоком, вопрос ждёт ответа (T10). */
export function ChatPanel({
  testId,
  canWrite,
  proposalsFor,
  empty = proposalsFor ? 'emptyReview' : 'empty',
}: {
  testId: string
  canWrite: boolean
  /** Версия плана, к которой можно применить предложение ассистента (S9). */
  proposalsFor?: string
  /** Подсказка пустого чата: о чём здесь говорят. */
  empty?: 'empty' | 'emptyIdea' | 'emptyReview' | 'emptyTask' | 'emptyAnalysis' | 'emptyReport'
}) {
  const { t } = useTranslation()
  const me = useMe()
  const nameOf = useMemberName()
  const chat = useChat(testId)
  const send = useSendMessage(testId)
  const [text, setText] = useState('')

  const messages = (chat.data?.messages ?? []).filter(visible)
  useChatStream(testId, messages.at(-1)?.id)
  useRefreshAfterTools(testId, chat.data?.messages)

  // Разговор длинный, а важна последняя реплика: лента сама уходит к ней.
  const feed = useRef<HTMLUListElement>(null)
  const count = messages.length
  useEffect(() => {
    if (feed.current && count > 0) feed.current.scrollTop = feed.current.scrollHeight
  }, [count])

  const pending = chat.data?.pending_question ?? null
  const last = chat.data?.messages.at(-1)
  const waiting = canWrite && awaitsAssistant(last)
  const overdue = useOverdue(waiting && last ? last.created_at : null)
  const failure = send.error instanceof ApiError ? send.error : null

  /** В одном чате пишут и автор, и аналитик: «Вы» — только про вошедшего. */
  function speaker(message: ChatMessage): string {
    if (message.role !== 'user') return t('tests.chat.roles.assistant')
    if (!message.author_id || message.author_id === me.data?.id) return t('tests.chat.roles.user')
    return nameOf(message.author_id)
  }

  function submit(event: React.SyntheticEvent) {
    event.preventDefault()
    const body = text.trim()
    if (body === '' || send.isPending) return
    send.mutate({ text: body }, { onSuccess: () => setText('') })
  }

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-serif text-lg font-semibold">{t('tests.chat.title')}</h2>
          <span className="text-xs text-muted-foreground">
            {t('tests.chat.tokens', { count: chat.data?.tokens_used ?? 0 })}
          </span>
        </div>

        {failure ? <Alert>{failure.message}</Alert> : null}

        <ul
          ref={feed}
          className="max-h-[60vh] space-y-3 overflow-y-auto"
          aria-label={t('tests.chat.title')}
        >
          {messages.length === 0 ? (
            <li className="text-sm text-muted-foreground">{t(`tests.chat.${empty}`)}</li>
          ) : null}
          {messages.map((message) => {
            const proposal = proposalOf(message)
            return (
              <li key={message.id} className="space-y-1">
                <p className="text-xs text-muted-foreground">{speaker(message)}</p>
                {proposal ? (
                  <Proposal testId={testId} proposal={proposal} versionId={proposalsFor} />
                ) : message.role === 'assistant' ? (
                  <Markdown>{message.text}</Markdown>
                ) : (
                  <p className="text-sm whitespace-pre-wrap">{message.text}</p>
                )}
              </li>
            )
          })}
        </ul>

        {waiting && !overdue ? (
          <output className="block animate-pulse text-sm text-muted-foreground">
            {t('tests.chat.thinking')}
          </output>
        ) : null}
        {overdue ? <Alert>{t('tests.chat.overdue')}</Alert> : null}

        {/* Ассистент остановился на вопросе: пока на него не ответят, шага не будет. */}
        {pending ? <Alert tone="info">{t('tests.chat.pending')}</Alert> : null}

        {canWrite ? (
          <form className="space-y-2" onSubmit={submit}>
            <Textarea
              rows={3}
              aria-label={t('tests.chat.input')}
              value={text}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) submit(event)
              }}
            />
            <Button type="submit" disabled={send.isPending || text.trim() === ''}>
              {t('tests.chat.send')}
            </Button>
            <p className="text-xs text-muted-foreground">{t('tests.chat.shortcut')}</p>
          </form>
        ) : null}
      </CardContent>
    </Card>
  )
}
