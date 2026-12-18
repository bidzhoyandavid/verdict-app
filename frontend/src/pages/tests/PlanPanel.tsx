import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import {
  type PlanIn,
  RANDOMIZATION_UNITS,
  REQUIRED_ANSWERS,
  type TestCard,
  useUpdatePlan,
} from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

/** Поля плана на экране. Обязательные ответы (T3) уходят в `answers`. */
const NUMBER_FIELDS = ['expected_effect', 'variants', 'baseline_value', 'units_per_day'] as const
const TEXT_FIELDS = ['guardrails', 'exclusions', 'audience', 'decision_rule', 'method'] as const

type Draft = Record<string, string>

function draftOf(test: TestCard): Draft {
  const plan = (test.plan?.plan ?? {}) as Record<string, unknown>
  const answers = (test.plan?.answers ?? {}) as Record<string, unknown>
  const value = (name: string) => {
    const found = plan[name] ?? answers[name]
    return found === null || found === undefined ? '' : String(found)
  }
  return {
    randomization_unit: value('randomization_unit'),
    ...Object.fromEntries([...NUMBER_FIELDS, ...TEXT_FIELDS].map((name) => [name, value(name)])),
  }
}

/** Что отправлять: обязательные ответы — в `answers`, остальное — в `fields`. */
function payloadOf(draft: Draft, initial: Draft): PlanIn {
  const fields: Record<string, unknown> = {}
  const answers: Record<string, unknown> = {}
  for (const [name, text] of Object.entries(draft)) {
    if (text === initial[name]) continue
    const numeric = (NUMBER_FIELDS as readonly string[]).includes(name)
    const value = text === '' ? null : numeric ? Number(text) : text
    if ((REQUIRED_ANSWERS as readonly string[]).includes(name)) answers[name] = value
    else fields[name] = value
  }
  // Пересчёт просим всегда: правка поля делает прежние числа неверными.
  return { fields, answers, recompute: true }
}

/**
 * S8. План теста: поля дизайна и предрасчёт.
 *
 * Пересчёт просит сервер той же правкой (`recompute` по умолчанию): показывать
 * рядом с новым полем старую выборку значит врать экраном.
 */
export function PlanPanel({ test, canEdit }: { test: TestCard; canEdit: boolean }) {
  const { t } = useTranslation()
  const initial = draftOf(test)
  const [draft, setDraft] = useState<Draft>(initial)
  const save = useUpdatePlan(test.id)
  const failure = save.error instanceof ApiError ? save.error : null

  const missing = new Set(test.missing_answers ?? [])
  const dirty = Object.keys(draft).some((name) => draft[name] !== initial[name])

  function set(name: string, value: string) {
    setDraft((current) => ({ ...current, [name]: value }))
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    save.mutate(payloadOf(draft, initial))
  }

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-serif text-lg font-semibold">{t('tests.plan.title')}</h2>
          <span className="text-xs text-muted-foreground">
            {t('tests.plan.version', { count: test.plan_versions })}
          </span>
        </div>

        {failure ? <Alert>{failure.message}</Alert> : null}
        {missing.size > 0 ? (
          <Alert>
            {t('tests.plan.missing', {
              fields: [...missing].map((name) => t(`tests.plan.fields.${name}`)).join(', '),
            })}
          </Alert>
        ) : null}

        <form className="space-y-3" onSubmit={submit}>
          <div className="space-y-2">
            <Label htmlFor="randomization_unit">{t('tests.plan.fields.randomization_unit')}</Label>
            <select
              id="randomization_unit"
              className="h-9 w-full rounded-md border bg-background px-2 text-sm"
              disabled={!canEdit}
              value={draft.randomization_unit}
              onChange={(event) => set('randomization_unit', event.target.value)}
            >
              <option value="">{t('tests.plan.notChosen')}</option>
              {RANDOMIZATION_UNITS.map((unit) => (
                <option key={unit} value={unit}>
                  {t(`tests.plan.units.${unit}`)}
                </option>
              ))}
            </select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            {NUMBER_FIELDS.map((name) => (
              <div key={name} className="space-y-2">
                <Label htmlFor={name}>{t(`tests.plan.fields.${name}`)}</Label>
                <Input
                  id={name}
                  type="number"
                  step="any"
                  disabled={!canEdit}
                  value={draft[name]}
                  onChange={(event) => set(name, event.target.value)}
                />
              </div>
            ))}
          </div>

          {TEXT_FIELDS.map((name) => (
            <div key={name} className="space-y-2">
              <Label htmlFor={name}>{t(`tests.plan.fields.${name}`)}</Label>
              <Textarea
                id={name}
                rows={2}
                disabled={!canEdit}
                value={draft[name]}
                onChange={(event) => set(name, event.target.value)}
              />
            </div>
          ))}

          {canEdit ? (
            <Button type="submit" disabled={!dirty || save.isPending}>
              {t('tests.plan.save')}
            </Button>
          ) : null}
        </form>

        <Estimate test={test} />
      </CardContent>
    </Card>
  )
}

/** Предрасчёт (T7): числа считает код, экран их только показывает. */
function Estimate({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const estimate = (test.plan?.estimate ?? {}) as Record<string, number | null>

  // Нет базового значения или эффекта — предрасчёта нет. Пустые числа честнее
  // выдуманных, поэтому экран говорит, чего не хватает (S8).
  if (!estimate.sample_total) {
    return <p className="text-sm text-muted-foreground">{t('tests.plan.noEstimate')}</p>
  }

  const rows: [string, string][] = [
    ['baseline', String(estimate.baseline)],
    ['mde_absolute', String(estimate.mde_absolute)],
    ['alpha', String(estimate.alpha)],
    ['power', String(estimate.power)],
    ['sample_per_group', String(estimate.sample_per_group)],
    ['sample_total', String(estimate.sample_total)],
    ['days', estimate.days === null ? '—' : String(estimate.days)],
  ]

  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm" aria-label={t('tests.plan.estimate')}>
      {rows.map(([name, value]) => (
        <div key={name} className="flex justify-between gap-2">
          <dt className="text-muted-foreground">{t(`tests.plan.estimateFields.${name}`)}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}
