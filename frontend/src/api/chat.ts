import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { API_PREFIX, type Json, type Payload, request } from './client'
import { TESTS_KEY } from './tests'

export type Chat = Json<'/api/v1/tests/{test_id}/messages', 'get'>
export type ChatMessage = Chat['messages'][number]
export type MessageIn = Payload<'/api/v1/tests/{test_id}/messages', 'post'>

function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

export function chatKey(testId: string) {
  return [...TESTS_KEY, testId, 'chat'] as const
}

export function useChat(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: chatKey(testId),
    queryFn: ({ signal }) => api<Chat>(`/tests/${testId}/messages`, { signal }),
  })
}

/**
 * Инструмент мог записать поле плана: без перечитывания рядом с ответом стояли бы
 * прежние числа. Следим за самой перепиской, а не за потоком: быстрый ответ
 * приходит уже с первой загрузкой чата, и потоку сообщать о нём нечего.
 */
export function useRefreshAfterTools(testId: string, messages: ChatMessage[] | undefined) {
  const queryClient = useQueryClient()
  const lastTool = messages?.findLast((message) => message.role === 'tool')?.id

  useEffect(() => {
    if (!lastTool) return
    void queryClient.invalidateQueries({
      queryKey: [...TESTS_KEY, testId],
      predicate: (query) => query.queryKey[2] !== 'chat',
    })
  }, [testId, lastTool, queryClient])
}

export function useSendMessage(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: MessageIn) =>
      api<ChatMessage>(`/tests/${testId}/messages`, { method: 'POST', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: chatKey(testId) }),
  })
}

/**
 * Ответ ассистента приходит потоком SSE: шаг делает воркер, и ждать его
 * ответом на POST нельзя — запрос висел бы минуты (tech-spec 3.1, 5.1).
 *
 * Поток продолжается с последнего показанного сообщения (`after`): обрыв связи
 * не заставляет экран перечитывать разговор.
 */
export function useChatStream(testId: string, lastMessageId: string | undefined) {
  const queryClient = useQueryClient()

  useEffect(() => {
    if (typeof EventSource === 'undefined') return
    const tail = lastMessageId ? `?after=${lastMessageId}` : ''
    const source = new EventSource(`${API_PREFIX}/tests/${testId}/stream${tail}`, {
      withCredentials: true,
    })

    source.addEventListener('message', (event) => {
      const message = JSON.parse((event as MessageEvent<string>).data) as ChatMessage
      queryClient.setQueryData<Chat>(chatKey(testId), (chat) => {
        if (!chat) return chat
        if (chat.messages.some((item) => item.id === message.id)) return chat
        // Вопрос ассистента останавливает шаг: экран подсвечивает его, пока
        // человек не ответит (HITL, T10).
        const pending = message.context?.kind === 'question' ? message : chat.pending_question
        return { ...chat, messages: [...chat.messages, message], pending_question: pending }
      })
    })

    // Поток живёт две минуты и закрывается сервером: react-query перечитает
    // переписку, а следующий render откроет поток заново.
    source.addEventListener('error', () => {
      source.close()
      void queryClient.invalidateQueries({ queryKey: chatKey(testId) })
    })

    return () => source.close()
  }, [testId, lastMessageId, queryClient])
}
