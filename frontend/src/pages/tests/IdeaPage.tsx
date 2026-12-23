import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'

import { ApiError } from '@/api/client'
import { type TestCard, useMoveTest, useRejectIdea, useRestoreIdea } from '@/api/tests'
import { useMe } from '@/api/auth'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { ChatPanel } from './ChatPanel'
import { TestFacts } from './TestFacts'
import { TestTitle } from './TestTitle'

/**
 * Идея из бэклога: обсудить с ассистентом, стоит ли она теста, и решить —
 * сделать тестом или отклонить с причиной.
 */
export function IdeaPage({ test }: { test: TestCard }) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const me = useMe()
  const toDesign = useMoveTest('design')
  const restore = useRestoreIdea(test.id)
  const [rejecting, setRejecting] = useState(false)
  const isAuthor = me.data?.id === test.author_id
  const failure = [toDesign.error, restore.error].find((error) => error instanceof ApiError)

  return (
    <div className="space-y-6 p-6">
      <Link to="/backlog" className="text-sm text-muted-foreground hover:underline">
        ← {t('nav.backlog')}
      </Link>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <TestTitle test={test} />
          <p className="text-sm text-muted-foreground">
            {t(test.rejected_at ? 'tests.backlog.rejected' : 'tests.backlog.idea')}
          </p>
        </div>
        {isAuthor && !test.rejected_at ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setRejecting(true)}>
              {t('tests.backlog.reject')}
            </Button>
            <Button
              disabled={toDesign.isPending}
              onClick={() =>
                toDesign.mutate(test.id, { onSuccess: () => void navigate(`/tests/${test.id}`) })
              }
            >
              {t('tests.backlog.toTest')}
            </Button>
          </div>
        ) : null}
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}
      {isAuthor ? null : <Alert tone="info">{t('tests.backlog.readOnly')}</Alert>}
      {test.rejected_at ? (
        <Alert tone="info">
          <p className="font-medium">
            {t('tests.backlog.rejectedOn', {
              date: new Date(test.rejected_at).toLocaleDateString(i18n.language),
            })}
          </p>
          <p className="whitespace-pre-line">{test.rejected_reason}</p>
          {isAuthor ? (
            <Button
              className="mt-2"
              size="sm"
              variant="outline"
              disabled={restore.isPending}
              onClick={() => restore.mutate()}
            >
              {t('tests.backlog.restore')}
            </Button>
          ) : null}
        </Alert>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
        <ChatPanel testId={test.id} canWrite={test.can_edit} empty="emptyIdea" />
        <TestFacts test={test} />
      </div>

      <RejectDialog testId={test.id} open={rejecting} onOpenChange={setRejecting} />
    </div>
  )
}

function RejectDialog({
  testId,
  open,
  onOpenChange,
}: {
  testId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const reject = useRejectIdea(testId)
  const [reason, setReason] = useState('')
  const failure = reject.error instanceof ApiError ? reject.error : null

  function submit(event: React.FormEvent) {
    event.preventDefault()
    reject.mutate({ reason: reason.trim() }, { onSuccess: () => onOpenChange(false) })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.backlog.rejectTitle')}</DialogTitle>
        <DialogDescription>{t('tests.backlog.rejectHint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={submit}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          <div className="space-y-2">
            <Label htmlFor="reject-reason">{t('tests.backlog.reason')}</Label>
            <Textarea
              id="reject-reason"
              rows={3}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </div>
          <Button type="submit" disabled={reject.isPending || reason.trim() === ''}>
            {t('tests.backlog.reject')}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  )
}
