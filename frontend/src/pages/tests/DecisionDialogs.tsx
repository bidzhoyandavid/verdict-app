import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'

import { ApiError } from '@/api/client'
import { type Review, type TestCard, useApprove, useReturn } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { PLAN_FIELDS } from './PlanPanel'
import { FORM_FIELDS } from './ReviewNotice'

/** Поля, к которым привязывают комментарий: форма автора и план. */
const REFERABLE = [...FORM_FIELDS, ...PLAN_FIELDS]

/** S9b-1. Одобрение: что оно значит и что ему мешает. Решает всё равно сервер. */
export function ApproveDialog({
  test,
  review,
  dirty,
  onOpenChange,
}: {
  test: TestCard
  review: Review
  dirty: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const approve = useApprove(test.id)
  const [comment, setComment] = useState('')
  const failure = approve.error instanceof ApiError ? approve.error : null

  const missing = test.missing_answers.map((name) => t(`tests.plan.fields.${name}`)).join(', ')
  const blockers = [
    ...(dirty ? [t('tests.submit.unsaved')] : []),
    ...(missing ? [t('tests.plan.missing', { fields: missing })] : []),
    ...(test.plan?.estimate.sample_total ? [] : [t('tests.plan.noEstimate')]),
    ...(review.attention.some((item) => item.level === 'blocker')
      ? [t('tests.verdict.needsVerifiedSql')]
      : []),
  ]

  function send(event: React.FormEvent) {
    event.preventDefault()
    if (!test.plan) return
    approve.mutate(
      { version_id: test.plan.id, comment: comment.trim() },
      { onSuccess: () => void navigate('/tests') },
    )
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.verdict.approveTitle')}</DialogTitle>
        <DialogDescription>
          {t('tests.verdict.approveHint', { number: test.plan?.number })}
        </DialogDescription>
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
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="approve-comment">{t('tests.verdict.optionalComment')}</Label>
            <Textarea
              id="approve-comment"
              rows={3}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>
          <Buttons
            label={t('tests.verdict.approve')}
            disabled={approve.isPending || blockers.length > 0}
            onCancel={() => onOpenChange(false)}
          />
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** S9b-2. Возврат: комментарий обязателен, поля — по желанию. */
export function ReturnDialog({
  test,
  dirty,
  onOpenChange,
}: {
  test: TestCard
  dirty: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const sendBack = useReturn(test.id)
  const [comment, setComment] = useState('')
  const [fields, setFields] = useState<string[]>([])
  const failure = sendBack.error instanceof ApiError ? sendBack.error : null

  function toggle(name: string, checked: boolean) {
    setFields((current) => (checked ? [...current, name] : current.filter((item) => item !== name)))
  }

  function send(event: React.FormEvent) {
    event.preventDefault()
    if (!test.plan) return
    sendBack.mutate(
      { version_id: test.plan.id, comment: comment.trim(), field_refs: fields },
      { onSuccess: () => void navigate('/tests') },
    )
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.verdict.returnTitle')}</DialogTitle>
        <DialogDescription>{t('tests.verdict.returnHint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          {dirty ? <Alert>{t('tests.verdict.editsLost')}</Alert> : null}
          <div className="space-y-1.5">
            <Label htmlFor="return-comment">{t('tests.verdict.whatToFix')}</Label>
            <Textarea
              id="return-comment"
              rows={4}
              required
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>
          <fieldset className="space-y-1.5">
            <legend className="text-sm font-medium">{t('tests.verdict.whichFields')}</legend>
            <div className="grid max-h-48 gap-1 overflow-y-auto sm:grid-cols-2">
              {REFERABLE.map((name) => (
                <label key={name} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={fields.includes(name)}
                    onChange={(event) => toggle(name, event.target.checked)}
                  />
                  {t(`tests.plan.fields.${name}`)}
                </label>
              ))}
            </div>
          </fieldset>
          <Buttons
            label={t('tests.verdict.returnSend')}
            disabled={sendBack.isPending || comment.trim() === ''}
            onCancel={() => onOpenChange(false)}
          />
        </form>
      </DialogContent>
    </Dialog>
  )
}

function Buttons({
  label,
  disabled,
  onCancel,
}: {
  label: string
  disabled: boolean
  onCancel: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="flex justify-end gap-2">
      <Button type="button" variant="outline" onClick={onCancel}>
        {t('common.cancel')}
      </Button>
      <Button type="submit" disabled={disabled}>
        {label}
      </Button>
    </div>
  )
}
