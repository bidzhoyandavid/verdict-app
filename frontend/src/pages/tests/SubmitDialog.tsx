import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'

import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import { type Review, type TestCard, useSubmitReview } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { AttentionList } from './AttentionList'

/**
 * S8b. Отправка аналитику: готовность, кому и комментарий.
 *
 * Готовность показана списком, а не спрятанной кнопкой: автор должен видеть,
 * чего не хватает. Решает всё равно сервер.
 */
export function SubmitDialog({
  test,
  review,
  dirty,
  open,
  onOpenChange,
}: {
  test: TestCard
  review: Review
  dirty: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const nameOf = useMemberName()
  const submit = useSubmitReview(test.id)
  const [reviewerId, setReviewerId] = useState('')
  const [comment, setComment] = useState('')

  const failure = submit.error instanceof ApiError ? submit.error : null
  const fixed = review.fixed_reviewer_id
  const blockers = [
    ...(dirty ? [t('tests.submit.unsaved')] : []),
    ...(test.missing_form.length > 0
      ? [
          t('tests.submit.missingForm', {
            fields: test.missing_form
              .map((name) => t(`tests.facts.${name === 'primary_metric_id' ? 'metric' : name}`))
              .join(', '),
          }),
        ]
      : []),
    ...(test.missing_answers.length > 0
      ? [
          t('tests.plan.missing', {
            fields: test.missing_answers.map((name) => t(`tests.plan.fields.${name}`)).join(', '),
          }),
        ]
      : []),
    ...(test.plan?.estimate.sample_total ? [] : [t('tests.plan.noEstimate')]),
    ...(review.reviewers.length === 0 ? [t('tests.submit.noReviewers')] : []),
  ]

  function send(event: React.FormEvent) {
    event.preventDefault()
    submit.mutate(
      { reviewer_id: reviewerId || null, comment: comment.trim() },
      { onSuccess: () => void navigate('/tests') },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.submit.title')}</DialogTitle>
        <DialogDescription>{t('tests.submit.hint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          {blockers.length > 0 ? (
            <Alert>
              <ul className="space-y-1">
                {blockers.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            </Alert>
          ) : (
            <p className="text-sm">{t('tests.submit.ready')}</p>
          )}

          <AttentionList items={review.attention} />

          {fixed ? (
            <p className="text-sm">{t('tests.submit.sameAnalyst', { name: nameOf(fixed) })}</p>
          ) : (
            <div className="space-y-1.5">
              <Label htmlFor="reviewer">{t('tests.submit.to')}</Label>
              <select
                id="reviewer"
                className="h-9 w-full rounded-lg border border-border bg-background px-3 text-sm"
                value={reviewerId}
                onChange={(event) => setReviewerId(event.target.value)}
              >
                <option value="">{t('tests.submit.pool')}</option>
                {review.reviewers.map((reviewer) => (
                  <option key={reviewer.user_id} value={reviewer.user_id}>
                    {t('tests.submit.reviewer', {
                      name: nameOf(reviewer.user_id),
                      load: reviewer.open_reviews,
                    })}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="review-comment">{t('tests.submit.comment')}</Label>
            <Textarea
              id="review-comment"
              rows={3}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={submit.isPending || blockers.length > 0}>
              {t('tests.submit.send')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
