import { cn } from 'cn'
import type * as React from 'react'

/**
 * Сообщение об ошибке или об успехе. `role="alert"` — чтобы экранный диктор
 * прочитал результат отправки формы, а не только зрячий пользователь.
 */
function Alert({
  className,
  tone = 'error',
  ...props
}: React.ComponentProps<'div'> & { tone?: 'error' | 'info' }) {
  return (
    <div
      role="alert"
      data-slot="alert"
      data-tone={tone}
      className={cn(
        'rounded-lg border px-3 py-2 text-sm',
        tone === 'error'
          ? 'border-destructive/30 bg-destructive/10 text-destructive'
          : 'border-border bg-muted text-foreground',
        className,
      )}
      {...props}
    />
  )
}

export { Alert }
