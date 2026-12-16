import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { z } from 'zod'

import { useForgotPassword } from '@/api/auth'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { AuthCard } from './AuthCard'

const schema = z.object({ email: z.string().trim().min(1).max(320) })
type Values = z.infer<typeof schema>

/**
 * «Забыли пароль?» (S1). Ответ одинаков для любой почты — по экрану нельзя
 * понять, зарегистрирован ли адрес в Verdict.
 */
export function ForgotPasswordPage() {
  const { t } = useTranslation()
  const forgot = useForgotPassword()
  const form = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { email: '' } })

  return (
    <AuthCard title={t('auth.forgot.title')} description={t('auth.forgot.subtitle')}>
      {forgot.isSuccess ? (
        <div className="space-y-4">
          <Alert tone="info">{t('auth.forgot.sent')}</Alert>
          <Button asChild variant="outline" size="lg" className="w-full">
            <Link to="/login">{t('auth.backToLogin')}</Link>
          </Button>
        </div>
      ) : (
        <form
          className="space-y-4"
          onSubmit={form.handleSubmit(async (values) => {
            await forgot.mutateAsync(values.email).catch(() => null)
          })}
          noValidate
        >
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
          <Button type="submit" size="lg" className="w-full" disabled={forgot.isPending}>
            {t('auth.forgot.submit')}
          </Button>
          <Link
            to="/login"
            className="block text-sm text-muted-foreground underline-offset-4 hover:underline"
          >
            {t('auth.backToLogin')}
          </Link>
        </form>
      )}
    </AuthCard>
  )
}
