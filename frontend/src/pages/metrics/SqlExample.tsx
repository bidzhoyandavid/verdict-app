import { useTranslation } from 'react-i18next'

import type { MetricType } from '@/api/catalog'
import { Button } from '@/components/ui/button'

// Только общий для PostgreSQL, ClickHouse и BigQuery синтаксис: пример
// показывают и тогда, когда подключение ещё не выбрано.
const SOURCE = `FROM shop.events
WHERE event_time >= {start} AND event_time < {end}
GROUP BY user_id`

const PURCHASE = "CASE WHEN event_name = 'purchase' THEN"

export const SQL_EXAMPLES: Record<MetricType, string> = {
  proportion: `SELECT user_id AS unit_id,
       MAX(${PURCHASE} 1 ELSE 0 END) AS value
${SOURCE}`,
  mean: `SELECT user_id AS unit_id,
       SUM(${PURCHASE} amount ELSE 0 END) AS value
${SOURCE}`,
  ratio: `SELECT user_id AS unit_id,
       SUM(${PURCHASE} amount ELSE 0 END) AS numerator,
       SUM(${PURCHASE} 1 ELSE 0 END) AS denominator
${SOURCE}`,
}

/** Пример SQL под тип метрики: что вернуть, видно по запросу, а не по описанию. */
export function SqlExample({
  type,
  onInsert,
}: {
  type: MetricType
  onInsert: (sql: string) => void
}) {
  const { t } = useTranslation()
  const sql = SQL_EXAMPLES[type]
  return (
    <div className="space-y-2 rounded-md border bg-muted/40 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-medium">{t(`metrics.sqlExample.${type}`)}</p>
        <Button type="button" size="sm" variant="outline" onClick={() => onInsert(sql)}>
          {t('metrics.sqlExample.insert')}
        </Button>
      </div>
      <pre className="overflow-x-auto text-xs whitespace-pre-wrap">{sql}</pre>
      <p className="text-xs text-muted-foreground">{t('metrics.sqlExample.hint')}</p>
    </div>
  )
}
