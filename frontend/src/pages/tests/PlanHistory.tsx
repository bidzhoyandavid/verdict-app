import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useMemberName } from '@/api/org'
import {
  type PlanVersion,
  type Review,
  type TestCard,
  usePlanChanges,
  usePlanVersions,
} from '@/api/tests'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { ChangeTable } from './ChangeTable'

type Approval = Review['approvals'][number]

/** История версий плана (S9, H1, S17): кто, когда, что изменил и кто под чем подписался. */
export function PlanHistory({ test, approvals }: { test: TestCard; approvals: Approval[] }) {
  const { t } = useTranslation()
  const versions = usePlanVersions(test.id)

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.history.title')}</h2>
        <ul className="space-y-3" aria-label={t('tests.history.title')}>
          {(versions.data ?? []).map((version) => (
            <Version
              key={version.id}
              testId={test.id}
              version={version}
              decisions={approvals.filter((approval) => approval.plan_version_id === version.id)}
            />
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}

function Version({
  testId,
  version,
  decisions,
}: {
  testId: string
  version: PlanVersion
  decisions: Approval[]
}) {
  const { t, i18n } = useTranslation()
  const nameOf = useMemberName()
  const [open, setOpen] = useState(false)
  // У первой версии сравнивать не с чем.
  const comparable = version.number > 1
  const changes = usePlanChanges(
    testId,
    open && comparable ? { number: version.number, against: version.number - 1 } : null,
  )

  return (
    <li className="space-y-1 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>
          {t('tests.history.version', { number: version.number })}
          <span className="text-muted-foreground">
            {version.created_by ? ` · ${nameOf(version.created_by)}` : ''}
            {` · ${new Date(version.created_at).toLocaleString(i18n.language)}`}
          </span>
        </span>
        {comparable ? (
          <Button
            variant="outline"
            size="sm"
            aria-expanded={open}
            aria-label={t('tests.history.changesOf', { number: version.number })}
            onClick={() => setOpen((current) => !current)}
          >
            {t('tests.history.changes')}
          </Button>
        ) : null}
      </div>
      {decisions.map((decision) => (
        <p key={decision.id} className="whitespace-pre-wrap text-muted-foreground">
          {/* Под версией подписывают не только дизайн: вывод и изменение плана — тоже. */}
          {t(`tests.history.${decision.kind}.${decision.decision}`, {
            name: nameOf(decision.reviewer_id),
          })}
          {decision.comment ? `: ${decision.comment}` : ''}
        </p>
      ))}
      {open && changes.data?.length === 0 ? (
        <p className="text-muted-foreground">{t('tests.history.same')}</p>
      ) : null}
      {open && changes.data?.length ? <ChangeTable changes={changes.data} /> : null}
    </li>
  )
}
