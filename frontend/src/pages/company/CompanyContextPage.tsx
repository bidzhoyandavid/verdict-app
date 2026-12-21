import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { z } from 'zod'

import { ApiError } from '@/api/client'
import { useCompany, useUpdateContext, useUpdateTimezone } from '@/api/org'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

const schema = z.object({
  business: z.string().max(4000),
  data_notes: z.string().max(4000),
})
type Values = z.infer<typeof schema>

/**
 * Контекст компании (A6): чем занимается и особенности данных. Уходит
 * ассистенту во всех шагах, поэтому правят только владелец и аналитик.
 */
export function CompanyContextPage() {
  const { t } = useTranslation()
  const company = useCompany()
  const update = useUpdateContext()
  const canEdit = usePermission('company.context.edit')

  const form = useForm<Values>({
    resolver: zodResolver(schema),
    values: {
      business: company.data?.context.business ?? '',
      data_notes: company.data?.context.data_notes ?? '',
    },
  })

  if (!company.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const failure = update.error instanceof ApiError ? update.error : null

  return (
    <div className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="space-y-1">
        <h1 className="font-serif text-2xl font-semibold">{t('nav.context')}</h1>
        <p className="text-sm text-muted-foreground">{t('context.subtitle')}</p>
      </div>

      <form
        className="space-y-4"
        onSubmit={form.handleSubmit(async (values) => {
          await update.mutateAsync(values).catch(() => null)
        })}
        noValidate
      >
        {failure ? <Alert>{failure.message}</Alert> : null}
        {update.isSuccess ? <Alert tone="info">{t('profile.saved')}</Alert> : null}
        <div className="space-y-1.5">
          <Label htmlFor="business">{t('context.business')}</Label>
          <Textarea
            id="business"
            rows={5}
            disabled={!canEdit}
            aria-describedby="business-hint"
            {...form.register('business')}
          />
          <p id="business-hint" className="text-xs text-muted-foreground">
            {t('context.businessHint')}
          </p>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="data_notes">{t('context.dataNotes')}</Label>
          <Textarea
            id="data_notes"
            rows={5}
            disabled={!canEdit}
            aria-describedby="data-notes-hint"
            {...form.register('data_notes')}
          />
          <p id="data-notes-hint" className="text-xs text-muted-foreground">
            {t('context.dataNotesHint')}
          </p>
        </div>
        {canEdit ? (
          <Button type="submit" disabled={update.isPending}>
            {t('common.save')}
          </Button>
        ) : (
          <p className="text-sm text-muted-foreground">{t('context.readOnly')}</p>
        )}
      </form>

      <Timezone current={company.data.timezone} canEdit={canEdit} />
    </div>
  )
}

/**
 * Пояс компании: по нему начинаются сутки теста и считаются рабочие дни.
 * Дни уже запущенных тестов он не сдвигает — их назвали люди.
 */
function Timezone({ current, canEdit }: { current: string; canEdit: boolean }) {
  const { t } = useTranslation()
  const update = useUpdateTimezone()
  const [zone, setZone] = useState(current)
  const failure = update.error instanceof ApiError ? update.error : null
  // Список браузера может не знать пояс, сохранённый сервером: не теряем его.
  const zones = Intl.supportedValuesOf('timeZone')
  const options = zones.includes(current) ? zones : [current, ...zones]

  return (
    <form
      className="space-y-4 border-t pt-6"
      onSubmit={(event) => {
        event.preventDefault()
        update.mutate({ timezone: zone })
      }}
    >
      <div className="space-y-1">
        <h2 className="font-serif text-lg font-semibold">{t('context.timezone')}</h2>
        <p className="text-sm text-muted-foreground">{t('context.timezoneHint')}</p>
      </div>
      {failure ? <Alert>{failure.message}</Alert> : null}
      {update.isSuccess ? <Alert tone="info">{t('profile.saved')}</Alert> : null}
      <div className="space-y-1.5">
        <Label htmlFor="timezone">{t('context.timezone')}</Label>
        <select
          id="timezone"
          className="h-9 w-full rounded-md border bg-background px-2 text-sm"
          disabled={!canEdit}
          value={zone}
          onChange={(event) => setZone(event.target.value)}
        >
          {options.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      {canEdit ? (
        <Button type="submit" disabled={update.isPending || zone === current}>
          {t('context.saveTimezone')}
        </Button>
      ) : null}
    </form>
  )
}
