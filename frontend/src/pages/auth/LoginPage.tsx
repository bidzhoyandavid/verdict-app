import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useNavigate } from 'react-router'
import { z } from 'zod'

import { useLogin, useMe } from '@/api/auth'
import { ApiError } from '@/api/client'
import { HOME_PATH } from '@/app/routes'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { AuthCard } from './AuthCard'

const schema = z.object({
  email: z.string().trim().min(1).max(320),
  password: z.string().min(1),
})

type Values = z.infer<typeof schema>

/** S1. Вход по почте и паролю. Регистрации без приглашения нет. */
export function LoginPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const me = useMe()
  const login = useLogin()
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: '', password: '' },
  })

  // Вошедшему форма не нужна: возвращаем туда, откуда его сюда отправили.
  const from = (location.state as { from?: string } | null)?.from ?? HOME_PATH
  if (me.data) return <Navigate to={from} replace />

  async function submit(values: Values) {
    // Отказ не роняем: его текст показывает Alert ниже по состоянию мутации.
    const signed = await login
      .mutateAsync({ email: values.email, password: values.password })
      .catch(() => null)
    if (signed) void navigate(from, { replace: true })
  }

  const failure = login.error instanceof ApiError ? login.error : null

  return (
    <AuthCard title={t('auth.login.title')} description={t('auth.login.subtitle')}>
      <form className="space-y-4" onSubmit={form.handleSubmit(submit)} noValidate>
        {failure ? <Alert>{failure.message}</Alert> : null}
        <div className="space-y-1.5">
          <Label htmlFor="email">{t('auth.fields.email')}</Label>
          <Input
            id="email"
            type="email"
            autoComplete="username"
            aria-invalid={Boolean(form.formState.errors.email)}
            {...form.register('email')}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="password">{t('auth.fields.password')}</Label>
          <Input
            id="password"
            type="password"
            autoComplete="current-password"
            aria-invalid={Boolean(form.formState.errors.password)}
            {...form.register('password')}
          />
        </div>
        <Button type="submit" size="lg" className="w-full" disabled={login.isPending}>
          {t('auth.login.submit')}
        </Button>
        <Link
          to="/forgot-password"
          className="block text-sm text-muted-foreground underline-offset-4 hover:underline"
        >
          {t('auth.login.forgot')}
        </Link>
      </form>
    </AuthCard>
  )
}
