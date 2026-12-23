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

/** Разделы контекста: сначала про бизнес, потом про данные и правила тестов. */
const SECTIONS = [
  'business',
  'audience',
  'funnel',
  'goals',
  'glossary',
  'data_notes',
  'test_rules',
  'seasonality',
] as const

const section = z.string().max(4000)
const schema = z.object({
  business: section,
  audience: section,
  funnel: section,
  goals: section,
  glossary: section,
  data_notes: section,
  test_rules: section,
  seasonality: section,
})
type Values = z.infer<typeof schema>

/**
 * Контекст компании (A6) по разделам: чем занимается, кто клиенты, как устроены
 * данные и какие правила у тестов. Разделы с примерами — видно, о чём рассказать. Уходит
 * ассистенту во всех шагах, поэтому правят только владелец и аналитик.
 */
export function CompanyContextPage() {
  const { t } = useTranslation()
  const company = useCompany()
  const update = useUpdateContext()
  const canEdit = usePermission('company.context.edit')

  const form = useForm<Values>({
    resolver: zodResolver(schema),
    values: Object.fromEntries(
      SECTIONS.map((name) => [name, company.data?.context[name] ?? '']),
    ) as Values,
  })

  if (!company.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const failure = update.error instanceof ApiError ? update.error : null
  const context = company.data.context
  const filled = SECTIONS.filter((name) => context[name]?.trim()).length

  return (
    <div className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="space-y-1">
        <h1 className="font-serif text-2xl font-semibold">{t('nav.context')}</h1>
        <p className="text-sm text-muted-foreground">{t('context.subtitle')}</p>
        <p className="text-sm font-medium">
          {t('context.filled', { filled, total: SECTIONS.length })}
        </p>
      </div>

      <form
        className="space-y-6"
        onSubmit={form.handleSubmit(async (values) => {
          await update.mutateAsync(values).catch(() => null)
        })}
        noValidate
      >
        {failure ? <Alert>{failure.message}</Alert> : null}
        {update.isSuccess ? <Alert tone="info">{t('profile.saved')}</Alert> : null}
        {SECTIONS.map((name) => (
          <div key={name} className="space-y-1.5">
            <Label htmlFor={name}>{t(`context.sections.${name}.title`)}</Label>
            <p id={`${name}-hint`} className="text-xs text-muted-foreground">
              {t(`context.sections.${name}.hint`)}
            </p>
            <Textarea
              id={name}
              rows={4}
              disabled={!canEdit}
              placeholder={t(`context.sections.${name}.example`)}
              aria-describedby={`${name}-hint`}
              {...form.register(name)}
            />
          </div>
        ))}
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
