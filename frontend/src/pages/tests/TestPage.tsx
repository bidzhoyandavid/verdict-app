import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'

import { useMe } from '@/api/auth'
import { useTest } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'

import { DesignPage } from './DesignPage'
import { ReviewPage } from './ReviewPage'

/**
 * Адрес у теста один: письма и карточки ведут на `/tests/{id}`, а экран
 * выбирает статус. На проверке аналитик видит S9, автор и продакт — S8.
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
  return reviewing ? <ReviewPage key={testId} test={test.data} /> : <DesignPage key={testId} />
}
