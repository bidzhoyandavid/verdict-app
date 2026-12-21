import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useChat, useSendMessage } from '@/api/chat'
import { ApiError } from '@/api/client'
import { type TestCard, useDevTask, useRun } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

import { ApprovedPlan } from './ApprovedPlan'
import { ChangeRequests } from './ChangeRequests'
import { ChatPanel } from './ChatPanel'
import { DevTaskPanel, hasTaskEdits, type TaskEdits } from './DevTaskPanel'
import { LaunchDialog } from './LaunchDialog'
import { ChangeDatesDialog } from './RunDialogs'

/** S16. Задача на разработку: дизайн одобрен, тест ещё не запущен. */
export function DevTaskPage({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const task = useDevTask(test.id)
  const run = useRun(test.id)
  const [edits, setEdits] = useState<TaskEdits>({})
  const [launching, setLaunching] = useState(false)
  const [moving, setMoving] = useState(false)

  if (!task.data || !run.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  // Пока просьба об изменении ждёт решения, запускать нельзя: неизвестно, по какому плану.
  const pending = run.data.changes.some((change) => change.status === 'pending')

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
          <p className="text-sm text-muted-foreground">
            {t(`tests.statuses.${test.status}`)} ·{' '}
            {t('tests.waiting', { count: test.waiting_days })}
          </p>
        </div>
        {run.data.can_manage ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setMoving(true)}>
              {t('tests.dates.open')}
            </Button>
            <Button disabled={pending} onClick={() => setLaunching(true)}>
              {t('tests.launch.open')}
            </Button>
          </div>
        ) : null}
      </div>

      {pending ? <Alert tone="info">{t('tests.launch.changePending')}</Alert> : null}
      {launching && run.data.can_manage ? (
        <LaunchDialog
          testId={test.id}
          run={run.data}
          dirty={hasTaskEdits(task.data, edits)}
          onOpenChange={setLaunching}
        />
      ) : null}
      {moving && run.data.can_manage ? (
        <ChangeDatesDialog test={test} run={run.data} onOpenChange={setMoving} />
      ) : null}

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="space-y-4">
          <ChangeRequests testId={test.id} run={run.data} />
          {task.data.can_edit && task.data.revision === 0 ? <Draft testId={test.id} /> : null}
          <DevTaskPanel test={test} task={task.data} edits={edits} onEdits={setEdits} />
          <ApprovedPlan test={test} />
        </div>
        <ChatPanel testId={test.id} canWrite={task.data.can_edit} empty="emptyTask" />
      </div>
    </div>
  )
}

/** Первый черновик: кнопка шлёт обычное сообщение, дальше задачу правят в чате. */
function Draft({ testId }: { testId: string }) {
  const { t } = useTranslation()
  const chat = useChat(testId)
  const send = useSendMessage(testId)
  const failure = send.error instanceof ApiError ? send.error : null
  // Последним написал человек — значит, ассистент ещё думает.
  const working = chat.data?.messages.at(-1)?.role === 'user'

  return (
    <Alert tone="info" className="space-y-2">
      {failure ? <p className="text-destructive">{failure.message}</p> : null}
      <p>{t(working ? 'tests.task.drafting' : 'tests.task.draftHint')}</p>
      <Button
        disabled={!chat.data || working || send.isPending}
        onClick={() => send.mutate({ text: t('tests.task.draftRequest') })}
      >
        {t('tests.task.draft')}
      </Button>
    </Alert>
  )
}
