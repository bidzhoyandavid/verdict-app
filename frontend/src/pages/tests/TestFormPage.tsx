import { zodResolver } from '@hookform/resolvers/zod'
import { useEffect, useState } from 'react'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { z } from 'zod'

import { useMetrics } from '@/api/catalog'
import { ApiError } from '@/api/client'
import { useTeams } from '@/api/org'
import {
  PLATFORMS,
  type TestIn,
  useCreateTest,
  useMoveTest,
  useTest,
  useUpdateTest,
} from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { useDefaultTeam } from './TeamSelect'

const schema = z.object({
  name: z.string().trim().min(1).max(200),
  team_id: z.string().min(1),
  change: z.string().trim().max(4000),
  hypothesis: z.string().trim().max(4000),
  audience: z.string().trim().max(4000),
  platform: z.enum(['web', 'ios', 'android', 'backend', 'other']),
  planned_start: z.string(),
  primary_metric_id: z.string(),
})

type Values = z.infer<typeof schema>

const EMPTY: Values = {
  name: '',
  team_id: '',
  change: '',
  hypothesis: '',
  audience: '',
  platform: 'web',
  planned_start: '',
  primary_metric_id: '',
}

/** Без этого тест не отправить на проверку: кто заполняет руками, видит сразу. */
const NEEDED_FOR_DESIGN = ['change', 'hypothesis', 'primary_metric_id'] as const

function payloadOf(values: Values): TestIn {
  return {
    name: values.name.trim(),
    team_id: values.team_id,
    change: values.change.trim(),
    hypothesis: values.hypothesis.trim(),
    audience: values.audience.trim(),
    platform: values.platform,
    planned_start: values.planned_start || null,
    primary_metric_id: values.primary_metric_id || null,
  }
}

/**
 * S7. Форма теста руками: «Сохранить в бэклог» или «Дальше: уточнения ассистента».
 * Обычный путь — разговор (`NewTestPage`), форма — для тех, кому так быстрее.
 *
 * Та же форма правит уже заведённый тест (`/tests/:testId/form`): поля те же, и
 * заводить второй экран ради кнопки «Сохранить» незачем.
 */
export function TestFormPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { testId } = useParams()
  const existing = useTest(testId ?? null)
  const teams = useTeams()
  const metrics = useMetrics()
  const canManage = usePermission('tests.manage')

  const create = useCreateTest()
  // Тест создан, а перевести его в дизайн не вышло: повторное нажатие должно
  // править его же, а не заводить второй с тем же названием.
  const [createdId, setCreatedId] = useState<string | null>(null)
  const savedId = testId ?? createdId
  const update = useUpdateTest(savedId ?? '')
  const toDesign = useMoveTest('design')

  const form = useForm<Values>({ resolver: zodResolver(schema), defaultValues: EMPTY })
  const { reset } = form
  const { errors } = form.formState

  useEffect(() => {
    const test = existing.data
    if (!test) return
    reset({
      name: test.name,
      team_id: test.team_id,
      change: test.change ?? '',
      hypothesis: test.hypothesis ?? '',
      audience: test.audience ?? '',
      platform: test.platform,
      planned_start: test.planned_start ?? '',
      primary_metric_id: test.primary_metric_id ?? '',
    })
  }, [existing.data, reset])

  const defaultTeam = useDefaultTeam()
  useEffect(() => {
    if (defaultTeam && !form.formState.dirtyFields.team_id && !testId) {
      form.setValue('team_id', defaultTeam)
    }
  }, [defaultTeam, form, testId])

  const failure = [create.error, update.error, toDesign.error].find(
    (error) => error instanceof ApiError,
  ) as ApiError | undefined

  async function save(values: Values): Promise<string | null> {
    const saved = savedId
      ? await update.mutateAsync(payloadOf(values)).catch(() => null)
      : await create.mutateAsync(payloadOf(values)).catch(() => null)
    if (saved) setCreatedId(saved.id)
    return saved?.id ?? null
  }

  async function onBacklog(values: Values) {
    const id = await save(values)
    if (id) void navigate(testId ? `/tests/${id}` : '/backlog')
  }

  /** Тест уже в дизайне: форма только сохраняется, переводить его некуда. */
  async function onSave(values: Values) {
    const id = await save(values)
    if (id) void navigate(`/tests/${id}`)
  }

  async function onDesign(values: Values) {
    const empty = NEEDED_FOR_DESIGN.filter((name) => values[name] === '')
    if (empty.length > 0) {
      empty.forEach((name) => form.setError(name, { type: 'required' }))
      form.setFocus(empty[0]!)
      return
    }
    const id = await save(values)
    if (!id) return
    const moved = await toDesign.mutateAsync(id).catch(() => null)
    if (moved) void navigate(`/tests/${id}`)
  }

  const busy = create.isPending || update.isPending || toDesign.isPending
  const inBacklog = !existing.data || existing.data.status === 'backlog'
  const readOnly = !canManage || (existing.data ? !existing.data.can_edit : false)

  function fieldError(name: keyof Values) {
    if (!errors[name]) return null
    return (
      <p id={`${name}-error`} className="text-xs text-destructive">
        {t(`tests.form.errors.${name}`)}
      </p>
    )
  }

  function invalid(name: keyof Values) {
    return errors[name] ? { 'aria-invalid': true, 'aria-describedby': `${name}-error` } : {}
  }

  return (
    <div className="space-y-6 p-6">
      <h1 className="font-serif text-2xl font-semibold">
        {testId ? t('tests.form.editTitle') : t('tests.form.title')}
      </h1>

      {failure ? <Alert>{failure.message}</Alert> : null}
      {readOnly ? <Alert>{t('tests.form.readOnly')}</Alert> : null}

      <form className="max-w-2xl space-y-4">
        <div className="space-y-2">
          <Label htmlFor="name">{t('tests.form.name')}</Label>
          <Input id="name" disabled={readOnly} {...invalid('name')} {...form.register('name')} />
          {fieldError('name')}
        </div>

        <div className="space-y-2">
          <Label htmlFor="team_id">{t('tests.form.team')}</Label>
          <select
            id="team_id"
            className="h-9 w-full rounded-md border bg-background px-2 text-sm"
            disabled={readOnly}
            {...form.register('team_id')}
          >
            {(teams.data?.teams ?? []).map((team) => (
              <option key={team.id} value={team.id}>
                {team.name}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-2">
          <Label htmlFor="change">{t('tests.form.change')}</Label>
          <Textarea
            id="change"
            rows={2}
            disabled={readOnly}
            {...invalid('change')}
            {...form.register('change')}
          />
          {fieldError('change')}
        </div>

        <div className="space-y-2">
          <Label htmlFor="hypothesis">{t('tests.form.hypothesis')}</Label>
          <Textarea
            id="hypothesis"
            rows={2}
            disabled={readOnly}
            {...invalid('hypothesis')}
            {...form.register('hypothesis')}
          />
          {fieldError('hypothesis')}
        </div>

        <div className="space-y-2">
          <Label htmlFor="primary_metric_id">{t('tests.form.metric')}</Label>
          <select
            id="primary_metric_id"
            className="h-9 w-full rounded-md border bg-background px-2 text-sm"
            disabled={readOnly}
            {...invalid('primary_metric_id')}
            {...form.register('primary_metric_id')}
          >
            <option value="">{t('tests.form.noMetric')}</option>
            {(metrics.data?.metrics ?? [])
              .filter((metric) => metric.status === 'active')
              .map((metric) => (
                <option key={metric.id} value={metric.id}>
                  {metric.name}
                </option>
              ))}
          </select>
          {fieldError('primary_metric_id')}
          {/* Метрики заводит аналитик (раздел 16): продакту — ссылка на каталог. */}
          <p className="text-xs text-muted-foreground">
            <Link to="/settings/metrics" className="underline">
              {t('tests.form.askMetric')}
            </Link>
          </p>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-2">
            <Label htmlFor="platform">{t('tests.form.platform')}</Label>
            <select
              id="platform"
              className="h-9 w-full rounded-md border bg-background px-2 text-sm"
              disabled={readOnly}
              {...form.register('platform')}
            >
              {PLATFORMS.map((platform) => (
                <option key={platform} value={platform}>
                  {t(`tests.platforms.${platform}`)}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-2">
            <Label htmlFor="planned_start">{t('tests.form.plannedStart')}</Label>
            <Input
              id="planned_start"
              type="date"
              disabled={readOnly}
              {...form.register('planned_start')}
            />
          </div>
        </div>

        <div className="space-y-2">
          <Label htmlFor="audience">{t('tests.form.audience')}</Label>
          <Textarea id="audience" rows={2} disabled={readOnly} {...form.register('audience')} />
        </div>

        {readOnly ? null : inBacklog ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={form.handleSubmit(onBacklog)}
            >
              {t('tests.form.saveBacklog')}
            </Button>
            <Button type="button" disabled={busy} onClick={form.handleSubmit(onDesign)}>
              {t('tests.form.toDesign')}
            </Button>
          </div>
        ) : (
          <Button type="button" disabled={busy} onClick={form.handleSubmit(onSave)}>
            {t('tests.form.saveAndBack')}
          </Button>
        )}
      </form>
    </div>
  )
}
