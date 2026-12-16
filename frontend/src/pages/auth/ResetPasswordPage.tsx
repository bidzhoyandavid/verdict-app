import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { z } from 'zod'

import { useResetPassword } from '@/api/auth'
import { ApiError } from '@/api/client'
import { HOME_PATH } from '@/app/routes'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { tokenFromHash } from '@/lib/token'

import { AuthCard } from './AuthCard'
import { PasswordFields, passwordPairSchema } from './PasswordFields'

type Values = z.infer<typeof passwordPairSchema>

/** Новый пароль по ссылке из письма (S1). Все прежние сессии закрываются. */
export function ResetPasswordPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const reset = useResetPassword()
  const token = tokenFromHash(globalThis.location?.hash ?? '')
  const form = useForm<Values>({
    resolver: zodResolver(passwordPairSchema),
    defaultValues: { password: '', repeat: '' },
  })

  const failure = reset.error instanceof ApiError ? reset.error : null

  if (!token) {
    return (
      <AuthCard title={t('auth.reset.title')}>
        <div className="space-y-4">
          <Alert>{t('auth.linkMissing')}</Alert>
          <Button asChild variant="outline" size="lg" className="w-full">
            <Link to="/forgot-password">{t('auth.forgot.submit')}</Link>
          </Button>
        </div>
      </AuthCard>
    )
  }

  async function submit(values: Values) {
    const me = await reset.mutateAsync({ token, password: values.password }).catch(() => null)
    if (me) void navigate(HOME_PATH, { replace: true })
  }

  return (
    <AuthCard title={t('auth.reset.title')} description={t('auth.reset.subtitle')}>
      <form className="space-y-4" onSubmit={form.handleSubmit(submit)} noValidate>
        {failure ? <Alert>{failure.message}</Alert> : null}
        <PasswordFields form={form} />
        <Button type="submit" size="lg" className="w-full" disabled={reset.isPending}>
          {t('auth.reset.submit')}
        </Button>
      </form>
    </AuthCard>
  )
}
