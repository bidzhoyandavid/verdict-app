import { useTranslation } from 'react-i18next'

import type { Section } from '@/app/routes'

/** Экран раздела, который ещё не сделан: показывает, на каком этапе он появится. */
export function PlaceholderPage({ section }: { section: Section }) {
  const { t } = useTranslation()
  const Icon = section.icon
  return (
    <div className="mx-auto max-w-3xl px-8 py-10">
      <h1 className="font-heading text-3xl font-semibold">{t(`nav.${section.titleKey}`)}</h1>
      <div className="mt-6 flex gap-4 rounded-2xl border bg-card p-6">
        <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-primary" />
        <div className="space-y-1">
          <p className="font-medium">{t('placeholder.comingOnStage', { stage: section.stage })}</p>
          <p className="text-sm text-muted-foreground">{t('placeholder.description')}</p>
        </div>
      </div>
    </div>
  )
}
