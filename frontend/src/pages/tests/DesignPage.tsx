import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'

import { useMe } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useMoveTest, useOverlaps, useReview, useSimilar, useTest } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { ChatPanel } from './ChatPanel'
import { hasEdits, type PlanEdits, PlanPanel } from './PlanPanel'
import { ReviewNotice } from './ReviewNotice'
import { SubmitDialog } from './SubmitDialog'
import { TestFacts } from './TestFacts'
import { TestTitle } from './TestTitle'

/** Шаги дизайна вверху экрана (screens-spec S8). */
const STEPS = ['talk', 'plan', 'review'] as const

/** Откуда автор отправляет на проверку (раздел 5). */
const SUBMITTABLE = new Set(['design', 'design_returned'])

/**
 * S8. Дизайн теста ведёт разговор: слева чат, справа то, что ассистент понял, и
 * план с предрасчётом. Править руками можно и то, и другое.
 */
export function DesignPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { testId = '' } = useParams()
  const test = useTest(testId)
  const overlaps = useOverlaps(testId)
  const similar = useSimilar(testId)
  const toBacklog = useMoveTest('backlog')
  const me = useMe()
  const review = useReview(testId)
  const [edits, setEdits] = useState<PlanEdits>({})
  const [submitting, setSubmitting] = useState(false)

  if (!test.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const current = test.data
  const canEdit = current.can_edit
  const isAuthor = me.data?.id === current.author_id
  const returned =
    current.status === 'design_returned'
      ? review.data?.approvals.find((approval) => approval.decision === 'returned')
      : undefined
  const failure = toBacklog.error instanceof ApiError ? toBacklog.error : null
  // Где мы — по тому, что уже есть, а не по статусу: статус меняет только
  // отправка на проверку. План готов — остаётся отправить аналитику.
  const talked = current.missing_form.length === 0
  const estimated = Object.keys(current.plan?.estimate ?? {}).length > 0
  const planned = talked && estimated && current.missing_answers.length === 0
  const done = planned ? 2 : talked ? 1 : 0

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <TestTitle test={current} />
          <p className="text-sm text-muted-foreground">
            {t(`tests.statuses.${current.status}`)} ·{' '}
            {t('tests.waiting', {
              count: current.waiting_days,
            })}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {canEdit ? (
            <Button
              variant="outline"
              disabled={toBacklog.isPending}
              onClick={() =>
                toBacklog.mutate(testId, { onSuccess: () => void navigate('/backlog') })
              }
            >
              {t('tests.design.toBacklog')}
            </Button>
          ) : null}
          {canEdit && review.data && SUBMITTABLE.has(current.status) ? (
            <Button onClick={() => setSubmitting(true)}>{t('tests.submit.open')}</Button>
          ) : null}
        </div>
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}
      {canEdit || isAuthor ? null : <Alert>{t('tests.form.readOnly')}</Alert>}
      {review.data ? (
        <ReviewNotice test={current} review={review.data} isAuthor={isAuthor} />
      ) : null}
      {review.data && submitting ? (
        <SubmitDialog
          test={current}
          review={review.data}
          dirty={hasEdits(current, edits)}
          open={submitting}
          onOpenChange={setSubmitting}
        />
      ) : null}

      <ol className="flex flex-wrap gap-3 text-sm" aria-label={t('tests.design.steps')}>
        {STEPS.map((step, index) => (
          <li
            key={step}
            aria-current={index === done ? 'step' : undefined}
            className={index <= done ? 'font-medium' : 'text-muted-foreground'}
          >
            {index + 1}. {t(`tests.design.step.${step}`)}
          </li>
        ))}
      </ol>

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <ChatPanel testId={testId} canWrite={canEdit} />

        <div className="space-y-4">
          <TestFacts test={current} />
          <PlanPanel
            test={current}
            canEdit={canEdit}
            edits={edits}
            onEdits={setEdits}
            flagged={returned?.field_refs}
          />

          {(overlaps.data ?? []).length > 0 ? (
            <Card>
              <CardContent className="space-y-2 p-4">
                <h2 className="font-serif text-lg font-semibold">{t('tests.design.overlaps')}</h2>
                {/* Пересечение — предупреждение, не запрет (T8). */}
                <ul className="space-y-1 text-sm">
                  {(overlaps.data ?? []).map((overlap) => (
                    <li key={overlap.test_id}>
                      <Link to={`/tests/${overlap.test_id}`} className="underline">
                        {overlap.name}
                      </Link>{' '}
                      <span className="text-muted-foreground">
                        {overlap.reasons
                          .map((reason) => t(`tests.design.reasons.${reason}`, reason))
                          .join(', ')}
                      </span>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          ) : null}

          {(similar.data ?? []).length > 0 ? (
            <Card>
              <CardContent className="space-y-2 p-4">
                <h2 className="font-serif text-lg font-semibold">{t('tests.design.similar')}</h2>
                {/* Похожий тест — подсказка про реалистичный эффект (H2–H4). */}
                <ul className="space-y-1 text-sm">
                  {(similar.data ?? []).map((item) => (
                    <li key={item.test_id}>
                      <Link to={`/tests/${item.test_id}`} className="underline">
                        {[item.code, item.name].filter(Boolean).join(' ')}
                      </Link>{' '}
                      <span className="text-muted-foreground">
                        {t(`tests.statuses.${item.status}`)}
                        {item.expected_effect === null || item.expected_effect === undefined
                          ? ''
                          : ` · ${t('tests.plan.fields.expected_effect')}: ${item.expected_effect}`}
                      </span>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          ) : null}
        </div>
      </div>
    </div>
  )
}
