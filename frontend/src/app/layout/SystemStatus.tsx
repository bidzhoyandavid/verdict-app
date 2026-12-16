import { cn } from 'cn'
import { useTranslation } from 'react-i18next'

import { useReadiness } from '@/api/system'

export function SystemStatus() {
  const { t } = useTranslation()
  const { data, isPending } = useReadiness()

  const state = isPending ? 'checking' : data?.status === 'ready' ? 'ready' : 'notReady'
  const text = t(`status.${state}`)

  return (
    <output
      aria-label={t('status.label')}
      className="flex items-center gap-2 text-xs text-muted-foreground"
    >
      {/* Цвет не единственный признак: рядом всегда текст состояния. */}
      <span
        aria-hidden
        className={cn(
          'size-2 rounded-full',
          state === 'ready' && 'bg-success',
          state === 'notReady' && 'bg-destructive',
          state === 'checking' && 'bg-muted-foreground/40',
        )}
      />
      <span>{text}</span>
      {data?.version && <span className="ml-auto tabular-nums">v{data.version}</span>}
    </output>
  )
}
