import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { type Example, useExampleAction, useExamples } from '@/api/catalog'
import { ApiError } from '@/api/client'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

import { ExampleDialog } from './ExampleDialog'

/** S5. Библиотека запросов: примеры, по которым ассистент пишет SQL в стиле компании. */
export function QueriesPage() {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [includeArchived, setIncludeArchived] = useState(false)
  const examples = useExamples(includeArchived)
  const canManage = usePermission('catalog.manage')
  const canPropose = usePermission('catalog.propose')
  const accept = useExampleAction('accept')
  const decline = useExampleAction('decline')
  const archive = useExampleAction('archive')

  const [openExampleId, setOpenExampleId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)

  if (!examples.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const failure = [accept.error, decline.error, archive.error].find(
    (error) => error instanceof ApiError,
  ) as ApiError | undefined

  // Поиск по названию и таблицам: так пример ищут и на S5, и из S7.
  const needle = search.trim().toLowerCase()
  const found = (examples.data.examples ?? []).filter(
    (example) =>
      needle === '' ||
      example.title.toLowerCase().includes(needle) ||
      (example.tables ?? []).some((table) => table.toLowerCase().includes(needle)),
  )

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="font-serif text-2xl font-semibold">{t('queries.title')}</h1>
        {canManage || canPropose ? (
          <Button onClick={() => setCreating(true)}>
            {canManage ? t('queries.add') : t('queries.propose')}
          </Button>
        ) : null}
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}

      <Input
        aria-label={t('queries.search')}
        placeholder={t('queries.search')}
        value={search}
        onChange={(event) => setSearch(event.target.value)}
      />

      {found.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {needle === '' ? t('queries.empty') : t('queries.nothingFound')}
        </p>
      ) : (
        <ul className="grid gap-3 lg:grid-cols-2">
          {found.map((example) => (
            <li key={example.id}>
              <ExampleRow
                example={example}
                canManage={canManage}
                onOpen={() => setOpenExampleId(example.id)}
                onAccept={() => accept.mutate({ exampleId: example.id })}
                onDecline={() => decline.mutate({ exampleId: example.id })}
                onArchive={() => archive.mutate({ exampleId: example.id })}
              />
            </li>
          ))}
        </ul>
      )}

      <label className="flex items-center gap-2 text-sm text-muted-foreground">
        <input
          type="checkbox"
          checked={includeArchived}
          onChange={(event) => setIncludeArchived(event.target.checked)}
        />
        {t('queries.showArchived')}
      </label>

      <ExampleDialog
        exampleId={openExampleId}
        creating={creating}
        onOpenChange={(open) => {
          if (!open) {
            setCreating(false)
            setOpenExampleId(null)
          }
        }}
      />
    </div>
  )
}

function ExampleRow({
  example,
  canManage,
  onOpen,
  onAccept,
  onDecline,
  onArchive,
}: {
  example: Example
  canManage: boolean
  onOpen: () => void
  onAccept: () => void
  onDecline: () => void
  onArchive: () => void
}) {
  const { t } = useTranslation()
  const proposed = example.status === 'proposed'
  const archived = example.status === 'archived'

  return (
    <Card>
      <CardContent className="space-y-2 p-4">
        <div className="flex items-start justify-between gap-2">
          <div>
            <p className="font-medium">{example.title}</p>
            <p className="text-xs text-muted-foreground">
              {(example.tables ?? []).join(', ') || t('queries.noTables')}
            </p>
          </div>
          <span className="text-xs text-muted-foreground">
            {t(`metrics.sqlStatus.${example.sql_status}`)}
          </span>
        </div>

        <p className="text-xs text-muted-foreground">
          {t(`queries.status.${example.status}`)}
          {example.version_count > 0
            ? ` · ${t('metrics.versions', { count: example.version_count })}`
            : ''}
          {/* Откуда пришло предложение (M4): без этого непонятно, что исправляли. */}
          {proposed && example.origin && Object.keys(example.origin).length > 0
            ? ` · ${t('queries.fromTest')}`
            : ''}
        </p>

        <div className="flex flex-wrap gap-2 pt-1">
          <Button variant="outline" onClick={onOpen}>
            {t('metrics.open')}
          </Button>
          {canManage && !archived ? (
            <>
              {proposed ? (
                <>
                  <Button variant="outline" onClick={onAccept}>
                    {t('metrics.accept')}
                  </Button>
                  <Button variant="outline" onClick={onDecline}>
                    {t('queries.decline')}
                  </Button>
                </>
              ) : null}
              <Button variant="outline" onClick={onArchive}>
                {t('metrics.archive')}
              </Button>
            </>
          ) : null}
        </div>
      </CardContent>
    </Card>
  )
}
