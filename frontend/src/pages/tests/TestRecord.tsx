import { useTranslation } from 'react-i18next'

import { type TestCard, useDevTask, useRun } from '@/api/tests'

import { ChangeRequests } from './ChangeRequests'
import { DevTaskPanel } from './DevTaskPanel'
import { Dates } from './RunPage'
import { TestTimeline } from './TestTimeline'

/**
 * S17. Как шёл завершённый тест: даты и досрочная остановка, просьбы изменить
 * план и чем они кончились, задача на разработку, полная история (H1). Всё только для чтения: после
 * решения сервер правок не принимает, и форма задачи это знает по `can_edit`.
 */
export function TestRecord({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const run = useRun(test.id)
  const task = useDevTask(test.id)

  return (
    <section className="space-y-4" aria-label={t('tests.record.title')}>
      <h2 className="font-serif text-lg font-semibold">{t('tests.record.title')}</h2>
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="space-y-4">
          {run.data ? <Dates run={run.data} running={false} /> : null}
          {run.data ? <ChangeRequests testId={test.id} run={run.data} /> : null}
        </div>
        {/* Задачу могли так и не написать: пустую не показываем. */}
        {task.data && task.data.revision > 0 ? (
          <DevTaskPanel test={test} task={task.data} edits={{}} onEdits={() => undefined} />
        ) : null}
      </div>
      <TestTimeline testId={test.id} />
    </section>
  )
}
