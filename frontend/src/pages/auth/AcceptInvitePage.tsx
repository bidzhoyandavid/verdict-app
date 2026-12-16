import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { z } from 'zod'

import { useAcceptInvite, useInviteInfo } from '@/api/auth'
import { ApiError } from '@/api/client'
import { HOME_PATH } from '@/app/routes'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { LOCALES, type Locale, rememberLocale } from '@/i18n'
import { tokenFromHash } from '@/lib/token'

import { AuthCard } from './AuthCard'
import { PasswordFields, passwordPairSchema } from './PasswordFields'

const schema = z.intersection(
  passwordPairSchema,
  z.object({ name: z.string().trim().min(1).max(200) }),
)
type Values = z.infer<typeof schema>

/** S1b. Принять приглашение и создать аккаунт. Самостоятельной регистрации нет. */
export function AcceptInvitePage() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const token = tokenFromHash(globalThis.location?.hash ?? '')
  const invite = useInviteInfo(token)
  const accept = useAcceptInvite()
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { name: '', password: '', repeat: '' },
  })

  const lookupFailed = invite.error instanceof ApiError ? invite.error : null
  const acceptFailed = accept.error instanceof ApiError ? accept.error : null

  if (!token || lookupFailed) {
    return (
      <AuthCard title={t('auth.invite.title')}>
        <div className="space-y-4">
          <Alert>{lookupFailed ? lookupFailed.message : t('auth.linkMissing')}</Alert>
          <Button asChild variant="outline" size="lg" className="w-full">
            <Link to="/login">{t('auth.backToLogin')}</Link>
          </Button>
        </div>
      </AuthCard>
    )
  }

  if (!invite.data) {
    return (
      <AuthCard title={t('auth.invite.title')}>
        <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
      </AuthCard>
    )
  }

  const info = invite.data
  async function submit(values: Values) {
    const me = await accept
      .mutateAsync({
        token,
        name: values.name,
        password: values.password,
        locale: i18n.language as Locale,
      })
      .catch(() => null)
    if (!me) return
    rememberLocale(i18n.language as Locale)
    void navigate(HOME_PATH, { replace: true })
  }

  return (
    <AuthCard
      title={t('auth.invite.title')}
      description={
        info.inviter_name
          ? t('auth.invite.byPerson', { person: info.inviter_name, company: info.company_name })
          : t('auth.invite.byCompany', { company: info.company_name })
      }
    >
      <form className="space-y-4" onSubmit={form.handleSubmit(submit)} noValidate>
        {acceptFailed ? <Alert>{acceptFailed.message}</Alert> : null}
        <dl className="space-y-1 text-sm">
          <div className="flex gap-2">
            <dt className="text-muted-foreground">{t('auth.fields.email')}:</dt>
            <dd>{info.email}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="text-muted-foreground">{t('auth.invite.role')}:</dt>
            <dd>{t(`roles.${info.role}`)}</dd>
          </div>
          {info.team_names.length > 0 ? (
            <div className="flex gap-2">
              <dt className="text-muted-foreground">{t('auth.invite.teams')}:</dt>
              <dd>{info.team_names.join(', ')}</dd>
            </div>
          ) : null}
        </dl>
        <div className="space-y-1.5">
          <Label htmlFor="name">{t('auth.fields.name')}</Label>
          <Input
            id="name"
            autoComplete="name"
            aria-invalid={Boolean(form.formState.errors.name)}
            {...form.register('name')}
          />
        </div>
        <PasswordFields form={form} />
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">{t('auth.fields.locale')}</legend>
          <div className="flex gap-2">
            {LOCALES.map((locale) => (
              <Button
                key={locale}
                type="button"
                variant={i18n.language === locale ? 'secondary' : 'outline'}
                aria-pressed={i18n.language === locale}
                onClick={() => void i18n.changeLanguage(locale)}
              >
                {t(`language.${locale}`)}
              </Button>
            ))}
          </div>
        </fieldset>
        <Button type="submit" size="lg" className="w-full" disabled={accept.isPending}>
          {t('auth.invite.submit')}
        </Button>
      </form>
    </AuthCard>
  )
}
