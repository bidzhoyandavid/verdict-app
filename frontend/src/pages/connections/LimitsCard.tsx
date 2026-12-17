import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Limits, useLimits, useSetLimits } from '@/api/warehouse'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const FIELDS: { key: keyof Limits; labelKey: string }[] = [
  { key: 'timeout_seconds', labelKey: 'timeout' },
  { key: 'max_result_rows', labelKey: 'resultRows' },
  { key: 'max_scanned_rows', labelKey: 'scannedRows' },
  { key: 'max_scanned_bytes', labelKey: 'scannedBytes' },
  { key: 'max_check_bytes', labelKey: 'checkBytes' },
]

/** S3. Лимиты Verdict на запрос: выше лимита — только с подтверждением (правило 15.1). */
export function LimitsCard({ canManage }: { canManage: boolean }) {
  const { t } = useTranslation()
  const limits = useLimits()
  const save = useSetLimits()
  // Правки поверх загруженных лимитов: пока их не трогали — показываем, что пришло.
  const [edited, setEdited] = useState<Limits | null>(null)

  if (!limits.data) return null
  const draft = edited ?? limits.data
  const setDraft = setEdited
  const failure = save.error instanceof ApiError ? save.error : null

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div>
          <h2 className="font-medium">{t('connections.limits.title')}</h2>
          <p className="text-xs text-muted-foreground">{t('connections.limits.hint')}</p>
        </div>

        {failure ? <Alert>{failure.message}</Alert> : null}
        {save.isSuccess && !failure ? (
          <p className="text-xs text-muted-foreground">{t('connections.limits.saved')}</p>
        ) : null}

        <form
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault()
            save.mutate(draft)
          }}
        >
          {FIELDS.map((field) => (
            <div key={field.key} className="space-y-1">
              <Label htmlFor={`limit-${field.key}`}>
                {t(`connections.limits.${field.labelKey}`)}
              </Label>
              <Input
                id={`limit-${field.key}`}
                inputMode="numeric"
                disabled={!canManage}
                value={String(draft[field.key])}
                onChange={(event) =>
                  setDraft({ ...draft, [field.key]: Number(event.target.value) || 0 })
                }
              />
            </div>
          ))}
          {canManage ? (
            <div className="sm:col-span-2">
              <Button type="submit" disabled={save.isPending}>
                {t('connections.limits.save')}
              </Button>
            </div>
          ) : null}
        </form>
      </CardContent>
    </Card>
  )
}
