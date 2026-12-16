import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { z } from 'zod'

import { useChangePassword, useMe, useUpdateProfile } from '@/api/auth'
import { ApiError } from '@/api/client'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { LOCALES, type Locale } from '@/i18n'

const profileSchema = z.object({
  name: z.string().trim().min(1).max(200),
  locale: z.enum(LOCALES),
})
type ProfileValues = z.infer<typeof profileSchema>

const passwordSchema = z.object({
  current_password: z.string().min(1),
  new_password: z.string().min(10).max(200),
})
type PasswordValues = z.infer<typeof passwordSchema>

/** Профиль: имя, язык, смена пароля, выход (меню профиля, screens-spec 0.1). */
export function ProfilePage() {
  const { t } = useTranslation()
  const me = useMe()
  const update = useUpdateProfile()
  const changePassword = useChangePassword()

  const profileForm = useForm<ProfileValues>({
    resolver: zodResolver(profileSchema),
    values: {
      name: me.data?.name ?? '',
      locale: (me.data?.locale ?? 'ru') as Locale,
    },
  })
  const passwordForm = useForm<PasswordValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current_password: '', new_password: '' },
  })

  if (!me.data) return null
  const passwordError = changePassword.error instanceof ApiError ? changePassword.error : null
  const profileError = update.error instanceof ApiError ? update.error : null

  return (
    <div className="mx-auto max-w-2xl space-y-6 p-6">
      <h1 className="font-serif text-2xl font-semibold">{t('profile.title')}</h1>

      <Card>
        <CardHeader>
          <CardTitle>{t('profile.account')}</CardTitle>
        </CardHeader>
        <CardContent>
          <form
            className="space-y-4"
            onSubmit={profileForm.handleSubmit(async (values) => {
              await update.mutateAsync(values).catch(() => null)
            })}
            noValidate
          >
            {profileError ? <Alert>{profileError.message}</Alert> : null}
            {update.isSuccess && !update.isPending ? (
              <Alert tone="info">{t('profile.saved')}</Alert>
            ) : null}
            <div className="space-y-1.5">
              <Label htmlFor="name">{t('auth.fields.name')}</Label>
              <Input
                id="name"
                aria-invalid={Boolean(profileForm.formState.errors.name)}
                {...profileForm.register('name')}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="locale">{t('auth.fields.locale')}</Label>
              <select
                id="locale"
                className="h-9 w-full rounded-lg border border-border bg-background px-3 text-sm"
                {...profileForm.register('locale')}
              >
                {LOCALES.map((locale) => (
                  <option key={locale} value={locale}>
                    {t(`language.${locale}`)}
                  </option>
                ))}
              </select>
            </div>
            <dl className="text-sm text-muted-foreground">
              <div className="flex gap-2">
                <dt>{t('auth.fields.email')}:</dt>
                <dd>{me.data.email}</dd>
              </div>
              <div className="flex gap-2">
                <dt>{t('auth.invite.role')}:</dt>
                <dd>{t(`roles.${me.data.role}`)}</dd>
              </div>
            </dl>
            <Button type="submit" disabled={update.isPending}>
              {t('common.save')}
            </Button>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t('profile.password')}</CardTitle>
        </CardHeader>
        <CardContent>
          <form
            className="space-y-4"
            onSubmit={passwordForm.handleSubmit(async (values) => {
              const done = await changePassword
                .mutateAsync(values)
                .then(() => true)
                .catch(() => false)
              if (done) passwordForm.reset()
            })}
            noValidate
          >
            {passwordError ? <Alert>{passwordError.message}</Alert> : null}
            {changePassword.isSuccess ? (
              <Alert tone="info">{t('profile.passwordChanged')}</Alert>
            ) : null}
            <div className="space-y-1.5">
              <Label htmlFor="current_password">{t('profile.currentPassword')}</Label>
              <Input
                id="current_password"
                type="password"
                autoComplete="current-password"
                aria-invalid={Boolean(passwordForm.formState.errors.current_password)}
                {...passwordForm.register('current_password')}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="new_password">{t('auth.fields.newPassword')}</Label>
              <Input
                id="new_password"
                type="password"
                autoComplete="new-password"
                aria-describedby="new-password-rule"
                aria-invalid={Boolean(passwordForm.formState.errors.new_password)}
                {...passwordForm.register('new_password')}
              />
              <p id="new-password-rule" className="text-xs text-muted-foreground">
                {t('auth.fields.passwordRule')}
              </p>
            </div>
            <Button type="submit" disabled={changePassword.isPending}>
              {t('profile.changePassword')}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  )
}
