import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import { type DevTask, type TestCard, useSaveDevTask } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { devTaskText, parameterRows, SECTIONS } from './devTaskText'

const FIELDS = ['flag_key', ...SECTIONS] as const
type Field = (typeof FIELDS)[number]

/**
 * Правка помнит текст, с которого началась: пока человек пишет, тот же раздел
 * может переписать ассистент, и сохранение не должно затереть его молча.
 */
export type TaskEdits = Partial<Record<Field, { from: string; text: string }>>

function changedFields(task: DevTask, edits: TaskEdits): Field[] {
  return FIELDS.filter((name) => edits[name] !== undefined && edits[name].text !== task[name])
}

export function hasTaskEdits(task: DevTask, edits: TaskEdits): boolean {
  return changedFields(task, edits).length > 0
}

/** S16. Текст задачи по разделам, параметры из плана и «Скопировать». */
export function DevTaskPanel({
  test,
  task,
  edits,
  onEdits,
}: {
  test: TestCard
  task: DevTask
  edits: TaskEdits
  onEdits: (change: (current: TaskEdits) => TaskEdits) => void
}) {
  const { t, i18n } = useTranslation()
  const nameOf = useMemberName()
  const save = useSaveDevTask(test.id)
  const failure = save.error instanceof ApiError ? save.error : null

  const changed = changedFields(task, edits)
  const conflicts = changed.filter((name) => edits[name]?.from !== task[name])
  const dirty = changed.length > 0

  function set(name: Field, text: string) {
    onEdits((current) => ({
      ...current,
      [name]: { from: current[name]?.from ?? task[name], text },
    }))
  }

  function keepMine(name: Field) {
    onEdits((current) => {
      const mine = current[name]
      return mine ? { ...current, [name]: { ...mine, from: task[name] } } : current
    })
  }

  function drop(name: Field) {
    onEdits((current) => ({ ...current, [name]: undefined }))
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const sent = edits
    save.mutate(
      {
        revision: task.revision,
        ...Object.fromEntries(changed.map((name) => [name, edits[name]?.text])),
      },
      {
        // Набранное, пока шёл запрос, остаётся правкой — уже поверх сохранённого.
        onSuccess: (saved) =>
          onEdits((current) =>
            Object.fromEntries(
              FIELDS.flatMap((name) => {
                const now = current[name]
                if (!now || now.text === sent[name]?.text) return []
                return [[name, { from: saved[name], text: now.text }]]
              }),
            ),
          ),
      },
    )
  }

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-serif text-lg font-semibold">{t('tests.task.title')}</h2>
          {task.updated_by && task.updated_at ? (
            <span className="text-xs text-muted-foreground">
              {t('tests.task.updated', {
                name: nameOf(task.updated_by),
                date: new Date(task.updated_at).toLocaleString(i18n.language),
              })}
            </span>
          ) : null}
        </div>

        {failure ? <Alert>{failure.message}</Alert> : null}
        {task.outdated ? (
          <Alert className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('tests.task.outdated')}</span>
            {task.can_edit && !dirty ? (
              <Button
                variant="outline"
                size="sm"
                disabled={save.isPending}
                onClick={() => save.mutate({ revision: task.revision })}
              >
                {t('tests.task.stillValid')}
              </Button>
            ) : null}
          </Alert>
        ) : null}

        <section className="space-y-2" aria-label={t('tests.task.parameters')}>
          <h3 className="text-sm font-medium">{t('tests.task.parameters')}</h3>
          <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
            {parameterRows(task, t, i18n.language).map(([label, value]) => (
              <div key={label}>
                <dt className="text-xs text-muted-foreground">{label}</dt>
                <dd className="whitespace-pre-wrap">{value}</dd>
              </div>
            ))}
          </dl>
          <p className="text-xs text-muted-foreground">{t('tests.task.parametersHint')}</p>
        </section>

        <form className="space-y-3" onSubmit={submit}>
          {FIELDS.map((name) => {
            const props = {
              id: `task-${name}`,
              disabled: !task.can_edit,
              value: edits[name]?.text ?? task[name],
              onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
                set(name, event.target.value),
            }
            return (
              <div key={name} className="space-y-1.5">
                <Label htmlFor={props.id}>{t(`tests.task.fields.${name}`)}</Label>
                {name === 'flag_key' ? (
                  <Input maxLength={100} {...props} />
                ) : (
                  <Textarea rows={6} maxLength={8000} {...props} />
                )}
                {conflicts.includes(name) ? (
                  <Alert className="space-y-2">
                    <p>{t('tests.task.conflict')}</p>
                    <p className="whitespace-pre-wrap text-foreground">{task[name] || '—'}</p>
                    <div className="flex flex-wrap gap-2">
                      <Button type="button" variant="outline" size="sm" onClick={() => drop(name)}>
                        {t('tests.task.takeTheirs')}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => keepMine(name)}
                      >
                        {t('tests.task.keepMine')}
                      </Button>
                    </div>
                  </Alert>
                ) : null}
              </div>
            )
          })}
          {task.can_edit ? (
            <div className="space-y-1.5">
              <Button type="submit" disabled={!dirty || conflicts.length > 0 || save.isPending}>
                {t('tests.task.save')}
              </Button>
              <p className="text-xs text-muted-foreground">{t('tests.task.reviewerHint')}</p>
            </div>
          ) : null}
        </form>

        {task.revision > 0 ? (
          <CopyTask text={devTaskText(test.name, task, t, i18n.language)} dirty={dirty} />
        ) : null}
      </CardContent>
    </Card>
  )
}

/** Копируется только сохранённое: в разработку уходит то, о чём узнал аналитик. */
function CopyTask({ text, dirty }: { text: string; dirty: boolean }) {
  const { t } = useTranslation()
  const [result, setResult] = useState<{ text: string; ok: boolean } | null>(null)
  // После правки «Скопировано» относилось бы уже к прежнему тексту.
  const shown = result?.text === text ? result : null

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setResult({ text, ok: true })
    } catch {
      // Без HTTPS буфер обмена браузер не даёт: показываем текст, чтобы взять руками.
      setResult({ text, ok: false })
    }
  }

  return (
    <div className="space-y-2 border-t border-border pt-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="outline" disabled={dirty} onClick={() => void copy()}>
          {t('tests.task.copy')}
        </Button>
        <output className="text-sm text-muted-foreground">
          {dirty ? t('tests.task.copySaved') : shown?.ok ? t('tests.task.copied') : ''}
        </output>
      </div>
      {shown && !shown.ok ? (
        <div className="space-y-1.5">
          <Label htmlFor="task-text">{t('tests.task.copyByHand')}</Label>
          <Textarea
            id="task-text"
            rows={10}
            readOnly
            value={text}
            onFocus={(event) => event.target.select()}
          />
        </div>
      ) : null}
    </div>
  )
}
