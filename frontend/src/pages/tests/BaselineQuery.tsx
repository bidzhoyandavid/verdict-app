import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useBaselineRun } from '@/api/tests'
import { Button } from '@/components/ui/button'

/** «Показать запрос» (S8): SQL, из которого взято базовое значение, и его цена. */
export function BaselineQuery({ testId, runId }: { testId: string; runId: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const run = useBaselineRun(testId, open ? runId : null)

  return (
    <div className="space-y-2">
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        {t(open ? 'tests.baseline.hide' : 'tests.baseline.show')}
      </Button>
      {open && run.data ? (
        <div className="space-y-1">
          <pre className="overflow-x-auto rounded-md border bg-muted p-3 text-xs">
            <code>{run.data.sql}</code>
          </pre>
          <p className="text-xs text-muted-foreground">
            {t('tests.baseline.scanned', { rows: run.data.estimate_rows ?? '—' })}
          </p>
        </div>
      ) : null}
      {open && run.isError ? (
        <p className="text-sm text-destructive">{t('tests.baseline.unavailable')}</p>
      ) : null}
    </div>
  )
}
