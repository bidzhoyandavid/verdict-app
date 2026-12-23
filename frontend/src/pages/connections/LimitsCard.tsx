import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Limits, useLimits, useSetLimits } from '@/api/warehouse'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { GIB } from '@/lib/numbers'

/** `unit` — сколько хранимых единиц в одной показанной: байты правят гигабайтами. */
const FIELDS: { key: keyof Limits; labelKey: string; unit?: number }[] = [
  { key: 'timeout_seconds', labelKey: 'timeout' },
  { key: 'max_result_rows', labelKey: 'resultRows' },
  { key: 'max_scanned_rows', labelKey: 'scannedRows' },
  { key: 'max_scanned_bytes', labelKey: 'scannedBytes', unit: GIB },
  { key: 'max_check_bytes', labelKey: 'checkBytes', unit: GIB },
]

/** S3. Лимиты Verdict на запрос: выше лимита — только с подтверждением (правило 15.1). */
export function LimitsCard({ canManage }: { canManage: boolean }) {
  const { t } = useTranslation()
  const limits = useLimits()
  const save = useSetLimits()
  // Правки поверх загруженных лимитов, текстом: «1,» на пути к «1,5» — ещё не число.
  const [edited, setEdited] = useState<Partial<Record<keyof Limits, string>>>({})

  if (!limits.data) return null
  const stored = limits.data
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
            const changed = FIELDS.flatMap(({ key, unit = 1 }) => {
              const text = edited[key]
              if (text === undefined) return []
              return [[key, Math.round((Number(text.replace(',', '.')) || 0) * unit)]]
            })
            save.mutate({ ...stored, ...Object.fromEntries(changed) })
          }}
        >
          {FIELDS.map((field) => (
            <div key={field.key} className="space-y-1">
              <Label htmlFor={`limit-${field.key}`}>
                {t(`connections.limits.${field.labelKey}`)}
              </Label>
              <Input
                id={`limit-${field.key}`}
                inputMode="decimal"
                disabled={!canManage}
                value={
                  edited[field.key] ??
                  String(Number((Number(stored[field.key]) / (field.unit ?? 1)).toFixed(3)))
                }
                onChange={(event) => setEdited({ ...edited, [field.key]: event.target.value })}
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
