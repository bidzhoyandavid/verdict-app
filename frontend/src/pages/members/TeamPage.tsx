import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'

import { ApiError } from '@/api/client'
import { useMembers, useSetTeamMembers, useTeam } from '@/api/org'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

import { type TeamDraft, TeamDialog } from './TeamDialog'

/**
 * S2b-3. Карточка команды: описание, участники с отметкой «одобряет».
 * Счётчики тестов появятся вместе с самими тестами (этапы 6–9).
 */
export function TeamPage() {
  const { t } = useTranslation()
  const { teamId = '' } = useParams()
  const team = useTeam(teamId)
  const members = useMembers()
  const setTeamMembers = useSetTeamMembers()
  const canManage = usePermission('teams.manage')
  const [draft, setDraft] = useState<TeamDraft | null>(null)
  const [adding, setAdding] = useState('')

  const failure =
    team.error instanceof ApiError
      ? team.error
      : setTeamMembers.error instanceof ApiError
        ? setTeamMembers.error
        : null

  if (failure && !team.data) {
    return (
      <div className="space-y-4 p-6">
        <Alert>{failure.message}</Alert>
        <Button asChild variant="outline">
          <Link to="/settings/members">{t('teams.backToMembers')}</Link>
        </Button>
      </div>
    )
  }
  if (!team.data || !members.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const current = team.data.members.map((member) => member.id)
  const outside = members.data.members.filter(
    (member) => !current.includes(member.id) && member.state !== 'disabled',
  )

  async function change(userIds: string[]) {
    await setTeamMembers.mutateAsync({ teamId, userIds }).catch(() => null)
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6 p-6">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h1 className="font-serif text-2xl font-semibold">{team.data.name}</h1>
          <p className="text-sm text-muted-foreground">{team.data.description || '—'}</p>
        </div>
        {canManage ? (
          <Button
            variant="outline"
            onClick={() =>
              setDraft({
                id: team.data.id,
                name: team.data.name,
                description: team.data.description,
                key: team.data.key,
                approverIds: team.data.approver_ids,
              })
            }
          >
            {t('common.edit')}
          </Button>
        ) : null}
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}

      <section className="space-y-3" aria-labelledby="team-members">
        <h2 id="team-members" className="text-sm font-medium text-muted-foreground">
          {t('members.title')}
        </h2>
        <ul className="divide-y divide-border rounded-xl border border-border">
          {team.data.members.length === 0 ? (
            <li className="p-3 text-sm text-muted-foreground">{t('teams.noMembers')}</li>
          ) : null}
          {team.data.members.map((member) => (
            <li key={member.id} className="flex items-center justify-between gap-3 p-3 text-sm">
              <div>
                <span className="block">{member.name || member.email}</span>
                <span className="block text-xs text-muted-foreground">
                  {t(`roles.${member.role}`)}
                  {member.approves ? ` · ${t('teams.approves')}` : ''}
                </span>
              </div>
              {canManage ? (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => void change(current.filter((id) => id !== member.id))}
                >
                  {t('teams.removeMember')}
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      </section>

      {canManage && outside.length > 0 ? (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            if (adding) void change([...current, adding])
            setAdding('')
          }}
        >
          <div className="space-y-1.5">
            <label htmlFor="add-member" className="text-sm font-medium">
              {t('teams.addMember')}
            </label>
            <select
              id="add-member"
              className="h-9 min-w-56 rounded-lg border border-border bg-background px-3 text-sm"
              value={adding}
              onChange={(event) => setAdding(event.target.value)}
            >
              <option value="">{t('teams.choosePerson')}</option>
              {outside.map((member) => (
                <option key={member.id} value={member.id}>
                  {member.name || member.email}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" variant="outline" disabled={!adding}>
            {t('teams.add')}
          </Button>
        </form>
      ) : null}

      <TeamDialog
        draft={draft}
        onOpenChange={(open) => !open && setDraft(null)}
        members={members.data.members}
      />
    </div>
  )
}
