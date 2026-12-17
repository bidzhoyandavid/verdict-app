import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type InviteIn, type Role, type Team, useInviteMembers } from '@/api/org'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { LOCALES, type Locale } from '@/i18n'

const ROLES: Role[] = ['product', 'analyst', 'owner']

/** Почты вводятся списком: по строке или через запятую — как удобно человеку. */
function parseEmails(raw: string): string[] {
  return [...new Set(raw.split(/[\s,;]+/).filter(Boolean))]
}

/** S2b-2. Пригласить: почты, роль, команды, язык письма. */
export function InviteDialog({
  open,
  onOpenChange,
  teams,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  teams: Team[]
}) {
  const { t, i18n } = useTranslation()
  const invite = useInviteMembers()
  const [emails, setEmails] = useState('')
  const [role, setRole] = useState<Role>('product')
  const [teamIds, setTeamIds] = useState<string[]>([])
  const [locale, setLocale] = useState<Locale>(i18n.language as Locale)

  const failure = invite.error instanceof ApiError ? invite.error : null
  const parsed = parseEmails(emails)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    const body: InviteIn = { emails: parsed, role, team_ids: teamIds, locale }
    const created = await invite.mutateAsync(body).catch(() => null)
    if (!created) return
    setEmails('')
    setTeamIds([])
    onOpenChange(false)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('members.invite.title')}</DialogTitle>
        <DialogDescription>{t('members.invite.subtitle')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={submit} noValidate>
          {failure ? <Alert>{failure.message}</Alert> : null}
          <div className="space-y-1.5">
            <Label htmlFor="emails">{t('members.invite.emails')}</Label>
            <Textarea
              id="emails"
              rows={3}
              value={emails}
              onChange={(event) => setEmails(event.target.value)}
              aria-describedby="emails-hint"
            />
            <p id="emails-hint" className="text-xs text-muted-foreground">
              {t('members.invite.emailsHint')}
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="role">{t('members.role')}</Label>
            <select
              id="role"
              className="h-9 w-full rounded-lg border border-border bg-background px-3 text-sm"
              value={role}
              onChange={(event) => setRole(event.target.value as Role)}
            >
              {ROLES.map((value) => (
                <option key={value} value={value}>
                  {t(`roles.${value}`)}
                </option>
              ))}
            </select>
          </div>
          {teams.length > 0 ? (
            <fieldset className="space-y-1.5">
              <legend className="text-sm font-medium">{t('members.teams')}</legend>
              {teams.map((team) => (
                <label key={team.id} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={teamIds.includes(team.id)}
                    onChange={(event) =>
                      setTeamIds((current) =>
                        event.target.checked
                          ? [...current, team.id]
                          : current.filter((id) => id !== team.id),
                      )
                    }
                  />
                  {team.name}
                </label>
              ))}
            </fieldset>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="letter-locale">{t('members.invite.letterLocale')}</Label>
            <select
              id="letter-locale"
              className="h-9 w-full rounded-lg border border-border bg-background px-3 text-sm"
              value={locale}
              onChange={(event) => setLocale(event.target.value as Locale)}
            >
              {LOCALES.map((value) => (
                <option key={value} value={value}>
                  {t(`language.${value}`)}
                </option>
              ))}
            </select>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={invite.isPending || parsed.length === 0}>
              {t('members.invite.submit')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
