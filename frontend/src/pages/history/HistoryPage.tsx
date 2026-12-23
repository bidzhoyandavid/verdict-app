import { useDeferredValue, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { useMetrics } from '@/api/catalog'
import { type HistoryFilter, type HistoryRow, useHistory } from '@/api/history'
import { useTeams } from '@/api/org'
import { Alert } from '@/components/ui/alert'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { TestCode } from '@/pages/tests/TestTitle'

const SELECT = 'h-9 w-full rounded-md border bg-background px-2 text-sm'

/**
 * S16-h. История тестов: что проверяли, что вышло и что решили. Эффект — из
 * анализа, по которому решали; экран числа не пересчитывает. Клик по тесту —
 * карточка завершённого теста (S17).
 */
export function HistoryPage() {
  const { t } = useTranslation()
  const [filter, setFilter] = useState<HistoryFilter>({})
  // Поиск уходит на сервер не на каждую букву, а когда ввод успокоился.
  const search = useDeferredValue(filter.q)
  const history = useHistory({ ...filter, q: search })
  const metrics = useMetrics(true)
  const teams = useTeams()
  const set = (change: Partial<HistoryFilter>) =>
    setFilter((current) => ({ ...current, ...change }))
  const metricName = (id: string | null) =>
    metrics.data?.metrics?.find((metric) => metric.id === id)?.name ?? '—'
  const teamName = (id: string) => teams.data?.teams.find((team) => team.id === id)?.name ?? '—'

  return (
    <div className="space-y-6 p-6">
      <h1 className="font-serif text-2xl font-semibold">{t('nav.history')}</h1>

      <form
        className="grid gap-3 md:grid-cols-3 xl:grid-cols-6"
        aria-label={t('history.filters')}
        onSubmit={(event) => event.preventDefault()}
      >
        <div className="space-y-1 md:col-span-3 xl:col-span-2">
          <Label htmlFor="history-q">{t('history.search')}</Label>
          <Input
            id="history-q"
            type="search"
            value={filter.q ?? ''}
            placeholder={t('history.searchHint')}
            onChange={(event) => set({ q: event.target.value })}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="history-metric">{t('history.metric')}</Label>
          <select
            id="history-metric"
            className={SELECT}
            value={filter.metricId ?? ''}
            onChange={(event) => set({ metricId: event.target.value || undefined })}
          >
            <option value="">{t('history.any')}</option>
            {(metrics.data?.metrics ?? []).map((metric) => (
              <option key={metric.id} value={metric.id}>
                {metric.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="history-team">{t('history.team')}</Label>
          <select
            id="history-team"
            className={SELECT}
            value={filter.teamId ?? ''}
            onChange={(event) => set({ teamId: event.target.value || undefined })}
          >
            <option value="">{t('tests.filters.allTeams')}</option>
            {(teams.data?.teams ?? []).map((team) => (
              <option key={team.id} value={team.id}>
                {team.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="history-decision">{t('history.decision')}</Label>
          <select
            id="history-decision"
            className={SELECT}
            value={filter.decision ?? ''}
            onChange={(event) =>
              set({ decision: (event.target.value || undefined) as HistoryFilter['decision'] })
            }
          >
            <option value="">{t('history.any')}</option>
            <option value="ship">{t('tests.decision.kinds.ship')}</option>
            <option value="no_ship">{t('tests.decision.kinds.no_ship')}</option>
          </select>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <Label htmlFor="history-from">{t('history.from')}</Label>
            <Input
              id="history-from"
              type="date"
              value={filter.dateFrom ?? ''}
              onChange={(event) => set({ dateFrom: event.target.value || undefined })}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="history-to">{t('history.to')}</Label>
            <Input
              id="history-to"
              type="date"
              value={filter.dateTo ?? ''}
              onChange={(event) => set({ dateTo: event.target.value || undefined })}
            />
          </div>
        </div>
      </form>

      {history.error ? <Alert>{(history.error as Error).message}</Alert> : null}
      {history.data?.summary ? (
        <Card>
          <CardContent className="p-4 text-sm" aria-label={t('history.summary')}>
            <p className="font-medium">
              {t('history.summaryOf', { metric: metricName(history.data.summary.metric_id) })}
            </p>
            <p className="text-muted-foreground">
              {t('history.summaryLine', {
                tests: history.data.summary.tests,
                shipped: history.data.summary.shipped,
                lift:
                  history.data.summary.typical_lift == null
                    ? '—'
                    : percent(history.data.summary.typical_lift),
              })}
            </p>
          </CardContent>
        </Card>
      ) : null}

      {!history.data ? (
        <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
      ) : history.data.rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('history.empty')}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm" aria-label={t('history.table')}>
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                {(['test', 'team', 'metric', 'effect', 'decision', 'date'] as const).map(
                  (column) => (
                    <th key={column} className="px-2 py-1 font-medium">
                      {t(`history.columns.${column}`)}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {history.data.rows.map((row) => (
                <Row
                  key={row.test_id}
                  row={row}
                  team={teamName(row.team_id)}
                  metric={metricName(row.primary_metric_id)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function Row({ row, team, metric }: { row: HistoryRow; team: string; metric: string }) {
  const { t, i18n } = useTranslation()
  const lift = row.effect?.relative_lift
  return (
    <tr className="border-t align-top">
      <td className="px-2 py-2">
        {row.code ? <TestCode code={row.code} /> : null}
        <Link to={`/tests/${row.test_id}`} className="font-medium hover:underline">
          {row.name}
        </Link>
        {row.verdict ? (
          <p className="text-xs text-muted-foreground">
            {t(`tests.analysis.verdicts.${row.verdict}`, row.verdict)}
          </p>
        ) : null}
      </td>
      <td className="px-2 py-2">{team}</td>
      <td className="px-2 py-2">{metric}</td>
      <td className="px-2 py-2">
        {lift == null ? '—' : percent(lift)}
        {row.effect?.significant === false ? (
          <span className="block text-xs text-muted-foreground">{t('history.notSignificant')}</span>
        ) : null}
      </td>
      <td className="px-2 py-2">
        {t(`tests.decision.kinds.${row.decision}`)}
        <span className="block whitespace-pre-line text-xs text-muted-foreground">
          {row.reason}
        </span>
      </td>
      <td className="px-2 py-2 whitespace-nowrap">
        {new Date(row.decided_at).toLocaleDateString(i18n.language)}
      </td>
    </tr>
  )
}

/** Относительный эффект: доля → проценты со знаком. */
function percent(raw: number): string {
  const value = Math.round(raw * 1000) / 10
  return `${value > 0 ? '+' : ''}${value} %`
}
