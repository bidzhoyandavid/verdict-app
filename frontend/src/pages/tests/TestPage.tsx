import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'

import { useMe } from '@/api/auth'
import { useTest } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'

import { AnalysisPage } from './AnalysisPage'
import { DesignPage } from './DesignPage'
import { DevTaskPage } from './DevTaskPage'
import { IdeaPage } from './IdeaPage'
import { ReportPage } from './ReportPage'
import { ReviewPage } from './ReviewPage'
import { RunPage } from './RunPage'

/** Тест запущен: идёт, остановлен досрочно или дошёл до даты остановки. */
const LAUNCHED = new Set(['running', 'stopped_early', 'analysis_due'])
/** Анализ начат или вывод вернули: прогоны (S11a, S11). */
const ANALYSED = new Set(['analysis', 'conclusion_returned'])
/** Анализ готов: отчёт (S12), решение (S14), после решения — карточка завершённого теста (S17). */
const REPORTED = new Set(['conclusion_review', 'concluded', 'decided'])

/**
 * Адрес у теста один: письма и карточки ведут на `/tests/{id}`, а экран
 * выбирает статус. Идею обсуждают на своём экране. На проверке аналитик видит S9, автор и продакт — S8;
 * после одобрения — задача на разработку (S16), после запуска — S10 (там же
 * начинают анализ), после начала анализа — S11a и S11, после анализа — отчёт S12.
 */
export function TestPage() {
  const { t } = useTranslation()
  const { testId = '' } = useParams()
  const test = useTest(testId)
  const me = useMe()
  const canReview = usePermission('tests.review')

  if (!test.data || !me.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const reviewing =
    test.data.status === 'design_review' && canReview && test.data.author_id !== me.data.id
  // key: несохранённые правки одного теста не должны переехать в другой.
  if (test.data.status === 'backlog') return <IdeaPage key={testId} test={test.data} />
  if (test.data.status === 'approved') return <DevTaskPage key={testId} test={test.data} />
  if (LAUNCHED.has(test.data.status)) return <RunPage key={testId} test={test.data} />
  if (ANALYSED.has(test.data.status)) return <AnalysisPage key={testId} test={test.data} />
  if (REPORTED.has(test.data.status)) return <ReportPage key={testId} test={test.data} />
  return reviewing ? <ReviewPage key={testId} test={test.data} /> : <DesignPage key={testId} />
}
