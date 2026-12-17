import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  useAddExampleVersion,
  useCreateExample,
  useExample,
  useExampleDiff,
  useRenameExample,
} from '@/api/catalog'
import { ApiError } from '@/api/client'
import { useConnections } from '@/api/warehouse'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { DataCheck } from '@/pages/catalog/DataCheck'

/** S5b. Пример запроса: форма, версии с разницей, проверка на данных. */
export function ExampleDialog({
  exampleId,
  creating,
  onOpenChange,
}: {
  exampleId: string | null
  creating: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const open = creating || exampleId !== null
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? (
        <DialogContent closeLabel={t('common.close')}>
          {creating ? (
            <ExampleForm onDone={() => onOpenChange(false)} />
          ) : (
            <ExampleCardView exampleId={exampleId as string} />
          )}
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

function ExampleForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const connections = useConnections()
  const canManage = usePermission('catalog.manage')
  const create = useCreateExample()

  const [title, setTitle] = useState('')
  const [whenToUse, setWhenToUse] = useState('')
  const [sql, setSql] = useState('')
  const [connectionId, setConnectionId] = useState('')

  const active = (connections.data?.connections ?? []).filter(
    (connection) => connection.status === 'active',
  )
  const failure = create.error instanceof ApiError ? create.error : null

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const chosen = connectionId || active[0]?.id
    if (!chosen) return
    create.mutate(
      { title, connection_id: chosen, when_to_use: whenToUse, sql },
      { onSuccess: onDone },
    )
  }

  return (
    <form className="space-y-4" onSubmit={submit}>
      <DialogTitle>{t('queries.newTitle')}</DialogTitle>
      <DialogDescription>
        {canManage ? t('queries.formHint') : t('metrics.proposeHint')}
      </DialogDescription>

      {failure ? <Alert>{failure.message}</Alert> : null}
      {/* Подключение обязательно: без него нет ни диалекта, ни места проверки. */}
      {active.length === 0 ? <Alert>{t('queries.needConnection')}</Alert> : null}

      <div className="space-y-2">
        <Label htmlFor="example-title">{t('queries.name')}</Label>
        <Input
          id="example-title"
          value={title}
          required
          onChange={(event) => setTitle(event.target.value)}
        />
      </div>

      <div className="space-y-2">
        <Label htmlFor="example-when">{t('queries.whenToUse')}</Label>
        <Textarea
          id="example-when"
          value={whenToUse}
          required
          onChange={(event) => setWhenToUse(event.target.value)}
        />
        <p className="text-xs text-muted-foreground">{t('queries.whenToUseHint')}</p>
      </div>

      {active.length > 1 ? (
        <div className="space-y-2">
          <Label htmlFor="example-connection">{t('metrics.connection')}</Label>
          <select
            id="example-connection"
            className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
            value={connectionId}
            onChange={(event) => setConnectionId(event.target.value)}
          >
            {active.map((connection) => (
              <option key={connection.id} value={connection.id}>
                {connection.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      <div className="space-y-2">
        <Label htmlFor="example-sql">{t('queries.sql')}</Label>
        <Textarea
          id="example-sql"
          value={sql}
          required
          rows={5}
          onChange={(event) => setSql(event.target.value)}
        />
        <p className="text-xs text-muted-foreground">{t('queries.tablesHint')}</p>
      </div>

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone}>
          {t('common.cancel')}
        </Button>
        <Button type="submit" disabled={create.isPending || active.length === 0}>
          {t('common.save')}
        </Button>
      </div>
    </form>
  )
}

function ExampleCardView({ exampleId }: { exampleId: string }) {
  const { t } = useTranslation()
  const card = useExample(exampleId)
  const canManage = usePermission('catalog.manage')
  const rename = useRenameExample(exampleId)
  const addVersion = useAddExampleVersion(exampleId)

  const [title, setTitle] = useState<string | null>(null)
  const [whenToUse, setWhenToUse] = useState('')
  const [sql, setSql] = useState('')
  const [diffOf, setDiffOf] = useState<string | null>(null)
  const [checking, setChecking] = useState<string | null>(null)
  const diff = useExampleDiff(exampleId, diffOf)

  if (!card.data) {
    return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const versions = card.data.versions ?? []
  const latest = versions[0]
  const failure = [rename.error, addVersion.error].find((error) => error instanceof ApiError) as
    ApiError | undefined

  function saveVersion(event: React.FormEvent) {
    event.preventDefault()
    addVersion.mutate(
      { when_to_use: whenToUse || (latest?.when_to_use ?? ''), sql },
      { onSuccess: () => setSql('') },
    )
  }

  return (
    <div className="space-y-4">
      <DialogTitle>{card.data.title}</DialogTitle>
      <DialogDescription>
        {t(`metrics.sqlStatus.${card.data.sql_status}`)} ·{' '}
        {(latest?.tables ?? []).join(', ') || t('queries.noTables')}
      </DialogDescription>

      {failure ? <Alert>{failure.message}</Alert> : null}

      {canManage ? (
        <div className="flex items-end gap-2">
          <div className="flex-1 space-y-1">
            <Label htmlFor="example-rename">{t('queries.name')}</Label>
            <Input
              id="example-rename"
              value={title ?? card.data.title}
              onChange={(event) => setTitle(event.target.value)}
            />
          </div>
          <Button
            variant="outline"
            onClick={() => rename.mutate(title ?? card.data.title)}
            disabled={rename.isPending || title === null || title === card.data.title}
          >
            {t('queries.rename')}
          </Button>
        </div>
      ) : null}

      <ul className="space-y-3">
        {versions.map((version) => (
          <li key={version.id} className="rounded-md border p-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-sm font-medium">
                {t('metrics.version', { number: version.number })}
              </p>
              <span className="text-xs text-muted-foreground">
                {version.verified_at ? t('metrics.verified') : t('metrics.needsCheck')}
              </span>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{version.when_to_use}</p>
            <pre className="mt-2 overflow-x-auto whitespace-pre-wrap text-xs">{version.sql}</pre>
            <p className="mt-1 text-xs text-muted-foreground">
              {t('queries.tables')}: {(version.tables ?? []).join(', ') || '—'}
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => setDiffOf(version.id)}>
                {t('queries.diff')}
              </Button>
              {canManage && version.id === latest?.id ? (
                <Button variant="outline" onClick={() => setChecking(version.id)}>
                  {t('metrics.check')}
                </Button>
              ) : null}
            </div>
          </li>
        ))}
      </ul>

      {diffOf && diff.data ? (
        <section className="space-y-1 rounded-md border p-3">
          <p className="text-sm font-medium">
            {diff.data.compared_to_number
              ? t('queries.diffWith', { number: diff.data.compared_to_number })
              : t('queries.diffFirst')}
          </p>
          {/* Разницу считает сервер: экран её только показывает, одну и ту же. */}
          <pre className="overflow-x-auto whitespace-pre-wrap text-xs">
            {(diff.data.sql_diff ?? []).join('\n')}
          </pre>
        </section>
      ) : null}

      {checking ? (
        <DataCheck versionId={checking} kind="example" onClose={() => setChecking(null)} />
      ) : null}

      {canManage ? (
        <form className="space-y-2" onSubmit={saveVersion}>
          <Label htmlFor="example-new-when">{t('queries.whenToUse')}</Label>
          <Textarea
            id="example-new-when"
            value={whenToUse || (latest?.when_to_use ?? '')}
            onChange={(event) => setWhenToUse(event.target.value)}
          />
          <Label htmlFor="example-new-sql">{t('queries.sql')}</Label>
          <Textarea
            id="example-new-sql"
            value={sql}
            required
            rows={4}
            onChange={(event) => setSql(event.target.value)}
          />
          <div className="flex justify-end">
            <Button type="submit" disabled={addVersion.isPending}>
              {t('queries.saveVersion')}
            </Button>
          </div>
        </form>
      ) : null}
    </div>
  )
}
