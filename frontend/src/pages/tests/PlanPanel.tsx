import { useTranslation } from 'react-i18next'

import { useMetrics } from '@/api/catalog'
import { ApiError } from '@/api/client'
import {
  RANDOMIZATION_UNITS,
  REQUIRED_ANSWERS,
  type TestCard,
  useReviewEdit,
  useUpdatePlan,
} from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { AssignmentCheckPanel } from './AssignmentCheck'
import { BaselineQuery } from './BaselineQuery'
import { percent } from './ChangeTable'

/** Поля плана на экране. Обязательные ответы (T3) уходят в `answers`. */
const NUMBER_FIELDS = [
  'expected_effect',
  'variants',
  'baseline_value',
  'baseline_std',
  'units_per_day',
] as const
const TEXT_FIELDS = ['guardrails', 'exclusions', 'audience', 'decision_rule', 'method'] as const
/**
 * Назначения (этап 7): где анализ узнаёт, кто в какой группе. Имена колонок и
 * таблицы — из хранилища клиента, поэтому шрифт моноширинный, а проверяет их сервер.
 */
const ASSIGNMENT_FIELDS = [
  'assignment_table',
  'assignment_unit_column',
  'assignment_variant_column',
  'control_variant',
  'assignment_experiment_column',
  'experiment_key',
  'assignment_time_column',
  'segment_columns',
] as const
/** Список в плане, строка через запятую на экране. */
const LIST_FIELDS = new Set<string>(['segment_columns'])

/** Все поля плана на экране: к ним аналитик привязывает комментарий (S9b-2). */
export const PLAN_FIELDS = [
  'randomization_unit',
  ...NUMBER_FIELDS,
  ...TEXT_FIELDS,
  ...ASSIGNMENT_FIELDS,
]

type Draft = Record<string, string>

/** Поля, которые человек изменил и ещё не сохранил. */
export type PlanEdits = Draft

/** Есть ли несохранённое: отправлять на проверку можно только сохранённый план. */
export function hasEdits(test: TestCard, edits: PlanEdits): boolean {
  const saved = draftOf(test)
  return Object.keys(edits).some((name) => edits[name] !== saved[name])
}

function draftOf(test: TestCard): Draft {
  const plan = (test.plan?.plan ?? {}) as Record<string, unknown>
  const answers = (test.plan?.answers ?? {}) as Record<string, unknown>
  const value = (name: string) => {
    const found = plan[name] ?? answers[name]
    if (Array.isArray(found)) return found.join(', ')
    return found === null || found === undefined ? '' : String(found)
  }
  return {
    randomization_unit: value('randomization_unit'),
    ...Object.fromEntries(
      [...NUMBER_FIELDS, ...TEXT_FIELDS, ...ASSIGNMENT_FIELDS].map((name) => [name, value(name)]),
    ),
  }
}

/** Что отправлять: обязательные ответы — в `answers`, остальное — в `fields`. */
function payloadOf(draft: Draft, initial: Draft) {
  const fields: Record<string, unknown> = {}
  const answers: Record<string, unknown> = {}
  for (const [name, text] of Object.entries(draft)) {
    if (text === initial[name]) continue
    const numeric = (NUMBER_FIELDS as readonly string[]).includes(name)
    const answer = (REQUIRED_ANSWERS as readonly string[]).includes(name)
    let value: unknown
    if (LIST_FIELDS.has(name)) {
      value = text
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
    } else if (text === '') {
      // Строковое поле плана пустым не бывает null: схема плана ждёт строку.
      value = numeric || answer ? null : ''
    } else {
      value = numeric ? Number(text) : text.trim()
    }
    if (answer) answers[name] = value
    else fields[name] = value
  }
  // Пересчёт просим всегда: правка поля делает прежние числа неверными.
  return { fields, answers, recompute: true }
}

/**
 * S8, S9. План теста: поля дизайна и предрасчёт.
 *
 * Пересчёт просит сервер той же правкой (`recompute` по умолчанию): показывать
 * рядом с новым полем старую выборку значит врать экраном.
 *
 * Хранятся только правки, а не копия плана: пока форма открыта, план меняет и
 * ассистент, и копия при сохранении вернула бы прежние значения.
 */
export function PlanPanel({
  test,
  canEdit,
  reviewing = false,
  edits,
  onEdits,
  flagged = [],
}: {
  test: TestCard
  canEdit: boolean
  /** Правит аналитик на проверке (S9b-3): новая версия поверх той, что на экране. */
  reviewing?: boolean
  edits: PlanEdits
  onEdits: (change: (current: PlanEdits) => PlanEdits) => void
  /** Поля, на которые указал аналитик, вернув тест (S9b-2). */
  flagged?: string[]
}) {
  const { t } = useTranslation()
  const metrics = useMetrics()
  const initial = draftOf(test)
  const draft: Draft = { ...initial, ...edits }
  const authorSave = useUpdatePlan(test.id)
  const reviewSave = useReviewEdit(test.id)
  const save = reviewing ? reviewSave : authorSave
  const failure = save.error instanceof ApiError ? save.error : null

  const missing = new Set(test.missing_answers ?? [])
  const dirty = hasEdits(test, edits)
  // Доле разброс не нужен: он следует из неё самой. Остальным метрикам без него
  // предрасчёт не посчитать.
  const metric = metrics.data?.metrics?.find((item) => item.id === test.primary_metric_id)
  const needsStd = (metric && metric.metric_type !== 'proportion') || draft.baseline_std !== ''
  const numbers = NUMBER_FIELDS.filter((name) => name !== 'baseline_std' || needsStd)

  function set(name: string, value: string) {
    onEdits((current) => ({ ...current, [name]: value }))
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const sent = edits
    const payload = payloadOf(draft, initial)
    const done = {
      // Набранное, пока шёл запрос, остаётся правкой.
      onSuccess: () =>
        onEdits((current) =>
          Object.fromEntries(
            Object.entries(current).filter(([name, value]) => sent[name] !== value),
          ),
        ),
    }
    if (!reviewing) {
      authorSave.mutate(payload, done)
    } else if (test.plan) {
      const { fields, answers } = payload
      reviewSave.mutate({ version_id: test.plan.id, fields, answers }, done)
    }
  }

  /** Отметка аналитика у поля: цветом и текстом, чтобы её услышал и диктор. */
  function mark(name: string) {
    if (!flagged.includes(name)) return null
    return (
      <p id={`${name}-flag`} className="text-xs text-destructive">
        {t('tests.review.flagged')}
      </p>
    )
  }

  function flag(name: string) {
    return flagged.includes(name)
      ? { 'aria-describedby': `${name}-flag`, className: 'border-destructive' }
      : {}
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
          <Alert tone="info">
            {t('tests.plan.missing', {
              fields: [...missing].map((name) => t(`tests.plan.fields.${name}`)).join(', '),
            })}
          </Alert>
        ) : null}

        <form className="space-y-3" onSubmit={submit}>
          <div className="space-y-2">
            <Label htmlFor="randomization_unit">{t('tests.plan.fields.randomization_unit')}</Label>
            {mark('randomization_unit')}
            <select
              id="randomization_unit"
              {...flag('randomization_unit')}
              className={`h-9 w-full rounded-md border bg-background px-2 text-sm ${
                flagged.includes('randomization_unit') ? 'border-destructive' : ''
              }`}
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
            {numbers.map((name) => (
              <div key={name} className="space-y-2">
                <Label htmlFor={name}>{t(`tests.plan.fields.${name}`)}</Label>
                {mark(name)}
                <Input
                  id={name}
                  {...flag(name)}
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
              {mark(name)}
              <Textarea
                id={name}
                {...flag(name)}
                rows={2}
                disabled={!canEdit}
                value={draft[name]}
                onChange={(event) => set(name, event.target.value)}
              />
            </div>
          ))}

          {/* legend скрыт для глаз: у fieldset с рамкой он разрывает линию. */}
          <fieldset className="space-y-3 border-t pt-3">
            <legend className="sr-only">{t('tests.assignments.title')}</legend>
            <h3 aria-hidden className="font-medium">
              {t('tests.assignments.title')}
            </h3>
            <p className="text-xs text-muted-foreground">{t('tests.assignments.hint')}</p>
            <div className="grid gap-3 sm:grid-cols-2">
              {ASSIGNMENT_FIELDS.map((name) => (
                <div
                  key={name}
                  className={`space-y-2 ${name === 'assignment_table' || name === 'segment_columns' ? 'sm:col-span-2' : ''}`}
                >
                  <Label htmlFor={name}>{t(`tests.plan.fields.${name}`)}</Label>
                  {mark(name)}
                  <Input
                    id={name}
                    {...flag(name)}
                    className={`font-mono ${flagged.includes(name) ? 'border-destructive' : ''}`}
                    disabled={!canEdit}
                    placeholder={t(`tests.assignments.placeholders.${name}`)}
                    value={draft[name]}
                    onChange={(event) => set(name, event.target.value)}
                  />
                </div>
              ))}
            </div>
          </fieldset>

          {canEdit ? (
            <Button type="submit" disabled={!dirty || save.isPending}>
              {t('tests.plan.save')}
            </Button>
          ) : null}
        </form>

        <AssignmentCheckPanel test={test} canRun={canEdit} dirty={dirty} />
        <Estimate test={test} />
        {test.plan?.baseline_run_id ? (
          <BaselineQuery testId={test.id} runId={test.plan.baseline_run_id} />
        ) : null}
      </CardContent>
    </Card>
  )
}

/** Предрасчёт (T7): числа считает код, экран их только показывает. */
function Estimate({ test }: { test: TestCard }) {
  const { t, i18n } = useTranslation()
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
  // Срок задан руками (продление, S10b): рядом — какой эффект за него поймаем.
  const fixed = Number(test.plan?.plan.duration_days) || null
  if (fixed) {
    rows.push(['duration_days', String(fixed)])
    if (estimate.duration_mde_relative != null) {
      rows.push(['duration_mde_relative', percent(estimate.duration_mde_relative, i18n.language)])
    }
  }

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
