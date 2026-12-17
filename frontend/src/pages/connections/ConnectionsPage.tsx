import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Connection, useConnections, useRevokeConnection } from '@/api/warehouse'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { ConnectionDialog, type ConnectionDraft } from './ConnectionDialog'
import { LimitsCard } from './LimitsCard'
import { TablesDialog } from './TablesDialog'

const NEW_CONNECTION: ConnectionDraft = {
  name: '',
  driver: 'postgres',
  host: '',
  port: '',
  database: '',
  username: '',
  options: {},
}

/** S3. Хранилище данных: подключения только на чтение, видимые таблицы, лимиты. */
export function ConnectionsPage() {
  const { t } = useTranslation()
  const connections = useConnections()
  const canManage = usePermission('connections.manage')
  const revoke = useRevokeConnection()

  const [draft, setDraft] = useState<ConnectionDraft | null>(null)
  const [tablesOf, setTablesOf] = useState<Connection | null>(null)

  if (!connections.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const failure = revoke.error instanceof ApiError ? revoke.error : null

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="font-serif text-2xl font-semibold">{t('connections.title')}</h1>
        {canManage ? (
          <Button onClick={() => setDraft(NEW_CONNECTION)}>{t('connections.add')}</Button>
        ) : null}
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}

      {connections.data.connections.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('connections.empty')}</p>
      ) : (
        <ul className="grid gap-3 lg:grid-cols-2">
          {connections.data.connections.map((connection) => (
            <li key={connection.id}>
              <Card>
                <CardContent className="space-y-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-medium">{connection.name}</p>
                      <p className="text-xs text-muted-foreground">
                        {t(`connections.drivers.${connection.driver}`)} · {connection.host}
                        {connection.port ? `:${connection.port}` : ''} · {connection.database}
                      </p>
                    </div>
                    <span className="text-xs text-muted-foreground">
                      {connection.status === 'revoked'
                        ? t('connections.revoked')
                        : t('connections.active')}
                    </span>
                  </div>

                  <p className="text-xs text-muted-foreground">
                    {connection.test_ok
                      ? `${t('connections.report.ok')} · ${t('connections.report.version')}: ${
                          connection.test_report?.server_version ?? ''
                        }`
                      : t('connections.neverTested')}
                    {' · '}
                    {connection.visible_tables > 0
                      ? t('connections.tablesCount', { count: connection.visible_tables })
                      : t('connections.tablesNone')}
                  </p>

                  {canManage && connection.status !== 'revoked' ? (
                    <div className="flex flex-wrap gap-2 pt-1">
                      <Button variant="outline" onClick={() => setTablesOf(connection)}>
                        {t('connections.tables')}
                      </Button>
                      <Button
                        variant="outline"
                        onClick={() =>
                          setDraft({
                            id: connection.id,
                            name: connection.name,
                            driver: connection.driver,
                            host: connection.host,
                            port: connection.port === null ? '' : String(connection.port),
                            database: connection.database,
                            username: connection.username,
                            options: connection.options ?? {},
                          })
                        }
                      >
                        {t('common.edit')}
                      </Button>
                      <Button variant="outline" onClick={() => revoke.mutate(connection.id)}>
                        {t('connections.revoke')}
                      </Button>
                    </div>
                  ) : null}
                </CardContent>
              </Card>
            </li>
          ))}
        </ul>
      )}

      <LimitsCard canManage={canManage} />

      <ConnectionDialog draft={draft} onOpenChange={(open) => (open ? null : setDraft(null))} />
      <TablesDialog
        connection={tablesOf}
        onOpenChange={(open) => (open ? null : setTablesOf(null))}
      />
    </div>
  )
}
