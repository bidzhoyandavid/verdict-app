import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import {
  type CatalogTable,
  type Connection,
  type VisibleTable,
  useSetVisibleTables,
  useVisibleTables,
} from '@/api/warehouse'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

/** S3, вкладка «Видимые таблицы»: что из хранилища видит Verdict. */
export function TablesDialog({
  connection,
  onOpenChange,
}: {
  connection: Connection | null
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  return (
    <Dialog open={connection !== null} onOpenChange={onOpenChange}>
      {connection ? (
        // Прижато к верху: по центру окно сдвигалось бы при каждой отметке, и
        // следующая галочка уезжала бы из-под курсора.
        <DialogContent closeLabel={t('common.close')} className="top-4 translate-y-0">
          <TablesForm
            key={connection.id}
            connection={connection}
            onDone={() => onOpenChange(false)}
          />
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

function key(table: { schema: string; table: string }): string {
  return `${table.schema}.${table.table}`
}

function TablesForm({ connection, onDone }: { connection: Connection; onDone: () => void }) {
  const { t } = useTranslation()
  const stored = useVisibleTables(connection.id)
  const save = useSetVisibleTables(connection.id)
  const [chosen, setChosen] = useState<Record<string, VisibleTable> | null>(null)

  if (!stored.data) {
    return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  // Каталог берётся из отчёта последнего теста: лезть в хранилище из экрана нельзя.
  const catalog: CatalogTable[] = connection.test_report?.catalog ?? []
  const current =
    chosen ?? Object.fromEntries(stored.data.tables.map((table) => [key(table), table]))
  const failure = save.error instanceof ApiError ? save.error : null

  function toggle(table: CatalogTable) {
    const next = { ...current }
    if (next[key(table)]) delete next[key(table)]
    else next[key(table)] = { schema: table.schema, table: table.table, excluded_columns: [] }
    setChosen(next)
  }

  function setExcluded(table: CatalogTable, value: string) {
    const chosenTable = current[key(table)]
    if (!chosenTable) return
    setChosen({
      ...current,
      [key(table)]: {
        ...chosenTable,
        excluded_columns: value
          .split(',')
          .map((column) => column.trim())
          .filter((column) => column !== ''),
      },
    })
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    const saved = await save
      .mutateAsync(Object.values(current))
      .then(() => true)
      .catch(() => false)
    if (saved) onDone()
  }

  return (
    <form className="space-y-4" onSubmit={submit}>
      <DialogTitle>{t('connections.tables')}</DialogTitle>
      <DialogDescription>{t('connections.tablesHint')}</DialogDescription>

      {failure ? <Alert>{failure.message}</Alert> : null}

      <ul className="max-h-80 space-y-2 overflow-y-auto">
        {catalog.map((table) => {
          const chosenTable = current[key(table)]
          return (
            <li key={key(table)} className="space-y-1 rounded-lg border border-border p-3">
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={chosenTable !== undefined}
                  onChange={() => toggle(table)}
                />
                {key(table)}
              </label>
              {chosenTable ? (
                <div className="space-y-1">
                  <Label htmlFor={`exclude-${key(table)}`} className="text-xs">
                    {t('connections.excludeColumns')}
                  </Label>
                  <Input
                    id={`exclude-${key(table)}`}
                    value={chosenTable.excluded_columns?.join(', ') ?? ''}
                    onChange={(event) => setExcluded(table, event.target.value)}
                  />
                  <p className="text-xs text-muted-foreground">
                    {table.columns?.map((column) => column.name).join(', ')}
                  </p>
                </div>
              ) : null}
            </li>
          )
        })}
      </ul>

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone}>
          {t('common.cancel')}
        </Button>
        <Button type="submit" disabled={save.isPending}>
          {t('common.save')}
        </Button>
      </div>
    </form>
  )
}
