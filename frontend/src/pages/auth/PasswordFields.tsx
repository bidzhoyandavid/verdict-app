import type { UseFormReturn } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { z } from 'zod'

import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

/** Правило пароля — как на бэкенде (S1b): от 10 символов, буквы и цифры. */
export const passwordSchema = z
  .string()
  .min(10)
  .max(200)
  .refine((value) => /\p{L}/u.test(value) && /\d/.test(value))

export const passwordPairSchema = z
  .object({ password: passwordSchema, repeat: z.string() })
  .refine((values) => values.password === values.repeat, { path: ['repeat'] })

export interface PasswordPair {
  password: string
  repeat: string
}

/** Новый пароль и повтор: одинаковые поля нужны и в S1b, и на сбросе пароля. */
export function PasswordFields<T extends PasswordPair>({ form }: { form: UseFormReturn<T> }) {
  const { t } = useTranslation()
  // Приведение: generic-формы react-hook-form не выводят литеральные имена полей.
  const register = form.register as unknown as (name: 'password' | 'repeat') => object
  const errors = form.formState.errors as { password?: unknown; repeat?: unknown }

  return (
    <>
      <div className="space-y-1.5">
        <Label htmlFor="password">{t('auth.fields.newPassword')}</Label>
        <Input
          id="password"
          type="password"
          autoComplete="new-password"
          aria-invalid={Boolean(errors.password)}
          aria-describedby="password-rule"
          {...register('password')}
        />
        <p id="password-rule" className="text-xs text-muted-foreground">
          {t('auth.fields.passwordRule')}
        </p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="repeat">{t('auth.fields.repeatPassword')}</Label>
        <Input
          id="repeat"
          type="password"
          autoComplete="new-password"
          aria-invalid={Boolean(errors.repeat)}
          {...register('repeat')}
        />
        {errors.repeat ? (
          <p className="text-xs text-destructive">{t('auth.fields.passwordsDiffer')}</p>
        ) : null}
      </div>
    </>
  )
}
