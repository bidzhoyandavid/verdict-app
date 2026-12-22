import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useMe } from '@/api/auth'
import { type ChatMessage, useChat, useChatStream, useSendMessage } from '@/api/chat'
import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

import { Proposal, proposalOf } from './Proposal'

/**
 * Сообщения инструментов в чате не показываем: это работа, а не разговор.
 * Исключение — предложенная правка плана: её применяет сам аналитик. Событие
 * конвейера (что нашёл код) — повод заговорить для модели; человек видит ответ.
 */
function visible(message: ChatMessage): boolean {
  return message.role === 'user' || message.role === 'assistant' || proposalOf(message) !== null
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
  empty?: 'empty' | 'emptyReview' | 'emptyTask' | 'emptyAnalysis' | 'emptyReport'
}) {
  const { t } = useTranslation()
  const me = useMe()
  const nameOf = useMemberName()
  const chat = useChat(testId)
  const send = useSendMessage(testId)
  const [text, setText] = useState('')

  const messages = (chat.data?.messages ?? []).filter(visible)
  useChatStream(testId, messages.at(-1)?.id)

  const pending = chat.data?.pending_question ?? null
  const failure = send.error instanceof ApiError ? send.error : null

  /** В одном чате пишут и автор, и аналитик: «Вы» — только про вошедшего. */
  function speaker(message: ChatMessage): string {
    if (message.role !== 'user') return t('tests.chat.roles.assistant')
    if (!message.author_id || message.author_id === me.data?.id) return t('tests.chat.roles.user')
    return nameOf(message.author_id)
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const body = text.trim()
    if (body === '') return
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

        <ul className="space-y-3" aria-label={t('tests.chat.title')}>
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
                ) : (
                  <p className="text-sm whitespace-pre-wrap">{message.text}</p>
                )}
              </li>
            )
          })}
        </ul>

        {/* Ассистент остановился на вопросе: пока на него не ответят, шага не будет. */}
        {pending ? <Alert>{t('tests.chat.pending')}</Alert> : null}

        {canWrite ? (
          <form className="space-y-2" onSubmit={submit}>
            <Textarea
              rows={3}
              aria-label={t('tests.chat.input')}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
            <Button type="submit" disabled={send.isPending || text.trim() === ''}>
              {t('tests.chat.send')}
            </Button>
          </form>
        ) : null}
      </CardContent>
    </Card>
  )
}
