import { useTranslation } from 'react-i18next'

import type { ChatMessage } from '@/api/chat'
import { ApiError } from '@/api/client'
import { type PlanChange, useReviewEdit } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

import { ChangeTable } from './ChangeTable'

/** Ответ инструмента `propose_plan_change`: что изменится и что отправить. */
interface PlanProposal {
  version_id: string
  fields: Record<string, unknown>
  answers: Record<string, unknown>
  changes: PlanChange[]
}

/** Предложение из сообщения инструмента; всё остальное — `null`. */
export function proposalOf(message: ChatMessage): PlanProposal | null {
  const context = message.context ?? {}
  if (message.role !== 'tool' || context.name !== 'propose_plan_change' || context.is_error)
    return null
  try {
    const found = JSON.parse(message.text) as Partial<PlanProposal> | null
    if (!found?.version_id || !Array.isArray(found.changes)) return null
    return {
      version_id: found.version_id,
      fields: found.fields ?? {},
      answers: found.answers ?? {},
      changes: found.changes,
    }
  } catch {
    // Длинный ответ инструмента сервер обрезает: такой JSON не разобрать, а
    // применять половину правки нельзя.
    return null
  }
}

/** «Пересчитай с …» (R3): предложил ассистент, применяет аналитик. */
export function Proposal({
  testId,
  proposal,
  versionId,
}: {
  testId: string
  proposal: PlanProposal
  /** Версия плана на экране; нет — смотрящий применить не может. */
  versionId?: string
}) {
  const { t } = useTranslation()
  const edit = useReviewEdit(testId)
  const failure = edit.error instanceof ApiError ? edit.error : null
  const { version_id, fields, answers } = proposal

  return (
    <div className="space-y-2 rounded-md border p-3">
      <p className="text-sm font-medium">{t('tests.chat.proposal')}</p>
      {failure ? <Alert>{failure.message}</Alert> : null}
      <ChangeTable changes={proposal.changes} />
      {versionId === version_id ? (
        <Button
          size="sm"
          disabled={edit.isPending}
          onClick={() => edit.mutate({ version_id, fields, answers })}
        >
          {t('tests.chat.applyProposal')}
        </Button>
      ) : null}
      {versionId && versionId !== version_id ? (
        <p className="text-xs text-muted-foreground">{t('tests.chat.oldProposal')}</p>
      ) : null}
    </div>
  )
}
