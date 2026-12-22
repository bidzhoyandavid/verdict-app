import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Report, useApproveConclusion, useReturnConclusion } from '@/api/reports'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

/**
 * Проверка вывода (S12): кто проверяет, прошлые возвраты с вопросами и — у
 * подписавшего план — «Одобрить вывод» и «Вернуть с вопросом». Решает сервер:
 * кнопки только не показывают то, что он всё равно отклонит.
 */
export function ConclusionPanel({ testId, report }: { testId: string; report: Report }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState<'approve' | 'return' | null>(null)
  const review = report.review
  const reviewers = review.reviewers.map((person) => person?.name).filter(Boolean)

  return (
    <Card>
      <CardContent className="space-y-3 pt-6">
        <h2 className="font-serif text-lg font-semibold">{t('tests.conclusion.title')}</h2>
        {reviewers.length ? (
          <p className="text-sm text-muted-foreground">
            {t('tests.conclusion.reviewers', { names: reviewers.join(', ') })}
          </p>
        ) : null}
        {review.history.length ? (
          <ul className="space-y-2 text-sm">
            {review.history.map((item) => (
              <li key={item.created_at} className="rounded-md border p-2">
                <p className="font-medium">
                  {t(`tests.conclusion.decisions.${item.decision}`, {
                    name: item.reviewer?.name ?? '—',
                  })}
                </p>
                {item.comment ? <p className="whitespace-pre-line">{item.comment}</p> : null}
              </li>
            ))}
          </ul>
        ) : null}
        {review.can_decide ? (
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setOpen('approve')}>{t('tests.conclusion.approve')}</Button>
            <Button variant="outline" onClick={() => setOpen('return')}>
              {t('tests.conclusion.return')}
            </Button>
          </div>
        ) : null}
      </CardContent>
      {open === 'approve' ? (
        <ApproveDialog testId={testId} report={report} onClose={() => setOpen(null)} />
      ) : null}
      {open === 'return' ? (
        <ReturnDialog testId={testId} report={report} onClose={() => setOpen(null)} />
      ) : null}
    </Card>
  )
}

function ApproveDialog({
  testId,
  report,
  onClose,
}: {
  testId: string
  report: Report
  onClose: () => void
}) {
  const { t } = useTranslation()
  const approve = useApproveConclusion(testId)
  const [comment, setComment] = useState('')
  const [early, setEarly] = useState(false)
  const needsEarly = report.review.needs_early_confirmation
  const failure = approve.error instanceof ApiError ? approve.error : null

  function send(event: React.FormEvent) {
    event.preventDefault()
    approve.mutate(
      { run_id: report.run_id, comment: comment.trim(), confirm_early_ship: early },
      { onSuccess: onClose },
    )
  }

  return (
    <Dialog open onOpenChange={(value) => (value ? null : onClose())}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.conclusion.approveTitle')}</DialogTitle>
        <DialogDescription>{t('tests.conclusion.approveHint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          {needsEarly ? (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                checked={early}
                onChange={(event) => setEarly(event.target.checked)}
              />
              {t('tests.conclusion.confirmEarly')}
            </label>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="conclusion-comment">{t('tests.verdict.optionalComment')}</Label>
            <Textarea
              id="conclusion-comment"
              rows={3}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={approve.isPending || (needsEarly && !early)}>
              {t('tests.conclusion.approve')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function ReturnDialog({
  testId,
  report,
  onClose,
}: {
  testId: string
  report: Report
  onClose: () => void
}) {
  const { t } = useTranslation()
  const sendBack = useReturnConclusion(testId)
  const [comment, setComment] = useState('')
  const failure = sendBack.error instanceof ApiError ? sendBack.error : null

  function send(event: React.FormEvent) {
    event.preventDefault()
    sendBack.mutate({ run_id: report.run_id, comment: comment.trim() }, { onSuccess: onClose })
  }

  return (
    <Dialog open onOpenChange={(value) => (value ? null : onClose())}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.conclusion.returnTitle')}</DialogTitle>
        <DialogDescription>{t('tests.conclusion.returnHint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          <div className="space-y-1.5">
            <Label htmlFor="conclusion-question">{t('tests.conclusion.question')}</Label>
            <Textarea
              id="conclusion-question"
              rows={4}
              required
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={onClose}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={sendBack.isPending || comment.trim() === ''}>
              {t('tests.conclusion.returnSend')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
