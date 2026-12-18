import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { useMe } from '@/api/auth'
import { useMetrics } from '@/api/catalog'
import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import { type Review, type TestCard, useReview, useTakeReview } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { AttentionList } from './AttentionList'
import { BaselineEditor } from './BaselineEditor'
import { ChatPanel } from './ChatPanel'
import { ApproveDialog, ReturnDialog } from './DecisionDialogs'
import { PlanHistory } from './PlanHistory'
import { hasEdits, type PlanEdits, PlanPanel } from './PlanPanel'
import { AnalystChanges } from './ReviewNotice'

/**
 * S9. Проверка дизайна. Кнопки рисуются по `can_take` и `can_decide` сервера:
 * правило закрепления (15.4) живёт в одном месте.
 */
export function ReviewPage({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const review = useReview(test.id)
  const nameOf = useMemberName()
  const take = useTakeReview(test.id)
  const [edits, setEdits] = useState<PlanEdits>({})
  const [dialog, setDialog] = useState<'approve' | 'return' | null>(null)

  if (!review.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const canDecide = review.data.can_decide
  const dirty = hasEdits(test, edits)
  const failure = take.error instanceof ApiError ? take.error : null
  const close = (open: boolean) => {
    if (!open) setDialog(null)
  }

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
          <p className="text-sm text-muted-foreground">
            {t(`tests.statuses.${test.status}`)}
            {test.author_id ? ` · ${t('tests.card.author', { name: nameOf(test.author_id) })}` : ''}
            {' · '}
            {t('tests.waiting', { count: test.waiting_days })}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {review.data.can_take ? (
            <Button disabled={take.isPending} onClick={() => take.mutate()}>
              {t('tests.verdict.take')}
            </Button>
          ) : null}
          {canDecide ? (
            <>
              <Button variant="outline" onClick={() => setDialog('return')}>
                {t('tests.verdict.return')}
              </Button>
              <Button onClick={() => setDialog('approve')}>{t('tests.verdict.approve')}</Button>
            </>
          ) : null}
        </div>
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}
      <Holder review={review.data} />
      {review.data.comment ? (
        <Alert tone="info">
          <p className="font-medium">{t('tests.verdict.authorComment')}</p>
          <p className="whitespace-pre-wrap">{review.data.comment}</p>
        </Alert>
      ) : null}

      {canDecide && dialog === 'approve' ? (
        <ApproveDialog test={test} review={review.data} dirty={dirty} onOpenChange={close} />
      ) : null}
      {canDecide && dialog === 'return' ? (
        <ReturnDialog test={test} dirty={dirty} onOpenChange={close} />
      ) : null}

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="space-y-4">
          <Card>
            <CardContent className="space-y-2 p-4">
              <AttentionList items={review.data.attention} />
              {review.data.attention.length === 0 ? (
                <p className="text-sm">{t('tests.attention.none')}</p>
              ) : null}
              {review.data.attention.some((item) => item.code.startsWith('metric_')) ? (
                <Link to="/settings/metrics" className="text-sm underline">
                  {t('tests.verdict.openCatalog')}
                </Link>
              ) : null}
            </CardContent>
          </Card>
          <Brief test={test} />
          <AnalystChanges test={test} />
          <PlanPanel test={test} canEdit={canDecide} reviewing edits={edits} onEdits={setEdits} />
          {canDecide ? <BaselineEditor test={test} /> : null}
          <PlanHistory test={test} approvals={review.data.approvals} />
        </div>
        <ChatPanel
          testId={test.id}
          canWrite={canDecide}
          proposalsFor={canDecide ? test.plan?.id : undefined}
        />
      </div>
    </div>
  )
}

/** Кто проверяет: остальным одобряющим видно, что тест уже занят. */
function Holder({ review }: { review: Review }) {
  const { t } = useTranslation()
  const me = useMe()
  const nameOf = useMemberName()
  const name = review.reviewer_id ? nameOf(review.reviewer_id) : ''

  function text(): string {
    if (review.can_decide) return t('tests.verdict.mine')
    if (review.can_take) {
      const sent = review.reviewer_id === me.data?.id
      return t(sent ? 'tests.verdict.sentToYou' : 'tests.verdict.free')
    }
    if (review.taken_at) return t('tests.review.taken', { name })
    if (name) return t('tests.review.assigned', { name })
    return t('tests.verdict.approversOnly')
  }

  return <Alert tone="info">{text()}</Alert>
}

/** Короткая форма автора (S7): из-за неё тест тоже возвращают. */
function Brief({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const metrics = useMetrics()
  const metric = metrics.data?.metrics?.find((item) => item.id === test.primary_metric_id)
  const rows: [string, string][] = [
    ['change', test.change],
    ['hypothesis', test.hypothesis],
    ['primary_metric_id', metric?.name ?? ''],
    ['platform', t(`tests.platforms.${test.platform}`)],
    ['planned_start', test.planned_start ?? ''],
  ]

  return (
    <Card>
      <CardContent className="space-y-2 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.form.editTitle')}</h2>
        <dl className="space-y-2 text-sm">
          {rows.map(([name, value]) => (
            <div key={name}>
              <dt className="text-xs text-muted-foreground">{t(`tests.plan.fields.${name}`)}</dt>
              <dd className="whitespace-pre-wrap">{value || '—'}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  )
}
