import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Member, type Role, type Team, useUpdateMember } from '@/api/org'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'

const ROLES: Role[] = ['product', 'analyst', 'owner']

/** Карточка участника (S2): роль и команды. Отключение — кнопкой в таблице. */
export function MemberDialog({
  member,
  onOpenChange,
  teams,
}: {
  member: Member | null
  onOpenChange: (open: boolean) => void
  teams: Team[]
}) {
  const { t } = useTranslation()
  return (
    <Dialog open={member !== null} onOpenChange={onOpenChange}>
      {member ? (
        <DialogContent closeLabel={t('common.close')}>
          <MemberForm
            key={member.id}
            member={member}
            teams={teams}
            onDone={() => onOpenChange(false)}
          />
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

function MemberForm({
  member,
  teams,
  onDone,
}: {
  member: Member
  teams: Team[]
  onDone: () => void
}) {
  const { t } = useTranslation()
  const update = useUpdateMember()
  const [role, setRole] = useState<Role>(member.role)
  const [teamIds, setTeamIds] = useState<string[]>(member.team_ids)

  const failure = update.error instanceof ApiError ? update.error : null

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    const saved = await update
      .mutateAsync({ userId: member.id, role, team_ids: teamIds })
      .then(() => true)
      .catch(() => false)
    if (saved) onDone()
  }

  return (
    <>
      <DialogTitle>{member.name || member.email}</DialogTitle>
      <DialogDescription>{member.email}</DialogDescription>
      <form className="mt-4 space-y-4" onSubmit={submit} noValidate>
        {failure ? <Alert>{failure.message}</Alert> : null}
        <div className="space-y-1.5">
          <Label htmlFor="member-role">{t('members.role')}</Label>
          <select
            id="member-role"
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
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">{t('members.teams')}</legend>
          {teams.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('teams.empty')}</p>
          ) : null}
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
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onDone}>
            {t('common.cancel')}
          </Button>
          <Button type="submit" disabled={update.isPending}>
            {t('common.save')}
          </Button>
        </div>
      </form>
    </>
  )
}
