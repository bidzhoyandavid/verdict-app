import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import {
  type Review,
  type TestCard,
  usePlanChanges,
  usePlanVersions,
  useWithdraw,
} from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

import { ChangeTable } from './ChangeTable'

/** Поля короткой формы: правят их на S7, а не в плане. */
export const FORM_FIELDS = new Set([
  'name',
  'change',
  'hypothesis',
  'platform',
  'planned_start',
  'primary_metric_id',
])

/** S8. Что происходит с проверкой: ждёт, взята, возвращена — и что поправил аналитик. */
export function ReviewNotice({
  test,
  review,
  isAuthor,
}: {
  test: TestCard
  review: Review
  isAuthor: boolean
}) {
  return (
    <div className="space-y-4">
      {test.status === 'design_review' ? (
        <InReview test={test} review={review} isAuthor={isAuthor} />
      ) : null}
      {test.status === 'design_returned' ? <Returned test={test} review={review} /> : null}
      <AnalystChanges test={test} />
    </div>
  )
}

function InReview({
  test,
  review,
  isAuthor,
}: {
  test: TestCard
  review: Review
  isAuthor: boolean
}) {
  const { t } = useTranslation()
  const nameOf = useMemberName()
  const withdraw = useWithdraw(test.id)
  const failure = withdraw.error instanceof ApiError ? withdraw.error : null
  const name = review.reviewer_id ? nameOf(review.reviewer_id) : ''
  const text = review.taken_at
    ? t('tests.review.taken', { name })
    : name
      ? t('tests.review.assigned', { name })
      : t('tests.review.waiting')

  return (
    <>
      {failure ? <Alert>{failure.message}</Alert> : null}
      <Alert tone="info" className="flex flex-wrap items-center justify-between gap-2">
        <span>{text}</span>
        {/* Отозвать можно, пока никто не взял (S8b). */}
        {isAuthor && !review.taken_at ? (
          <Button
            variant="outline"
            size="sm"
            disabled={withdraw.isPending}
            onClick={() => withdraw.mutate()}
          >
            {t('tests.review.withdraw')}
          </Button>
        ) : null}
      </Alert>
    </>
  )
}

function Returned({ test, review }: { test: TestCard; review: Review }) {
  const { t } = useTranslation()
  const nameOf = useMemberName()
  const last = review.approvals.find((approval) => approval.decision === 'returned')
  if (!last) return null

  return (
    <Alert className="space-y-2">
      <p className="font-medium">
        {t('tests.review.returned', { name: nameOf(last.reviewer_id) })}
      </p>
      <p className="whitespace-pre-wrap">{last.comment}</p>
      {last.field_refs.length > 0 ? (
        <p>
          {t('tests.review.fix', {
            fields: last.field_refs.map((name) => t(`tests.plan.fields.${name}`, name)).join(', '),
          })}
        </p>
      ) : null}
      {last.field_refs.some((name) => FORM_FIELDS.has(name)) ? (
        <Link to={`/tests/${test.id}/form`} className="underline">
          {t('tests.design.openForm')}
        </Link>
      ) : null}
    </Alert>
  )
}

/**
 * Правки аналитика (S9b-3): от последней версии автора до нынешней. Как только
 * автор сохранит свою, список пуст — он их увидел и принял план обратно.
 */
export function AnalystChanges({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const versions = usePlanVersions(test.id)
  // Сервер отдаёт версии от новой к старой.
  const latest = versions.data?.[0]
  const own = versions.data?.find((version) => version.created_by === test.author_id)
  const changed = latest && own && latest.number > own.number
  const changes = usePlanChanges(
    test.id,
    changed ? { number: latest.number, against: own.number } : null,
  )
  if (!changed || !changes.data || changes.data.length === 0) return null

  return (
    <section className="space-y-2" aria-label={t('tests.changes.title')}>
      <h2 className="font-serif text-lg font-semibold">{t('tests.changes.title')}</h2>
      <ChangeTable changes={changes.data} />
    </section>
  )
}
