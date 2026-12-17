import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { HOME_PATH } from '@/app/routes'
import { Button } from '@/components/ui/button'

export function NotFoundPage() {
  const { t } = useTranslation()
  return (
    <div className="mx-auto max-w-3xl px-8 py-10">
      <h1 className="font-heading text-3xl font-semibold">{t('notFound.title')}</h1>
      <Button asChild className="mt-6">
        <Link to={HOME_PATH}>{t('notFound.back')}</Link>
      </Button>
    </div>
  )
}
