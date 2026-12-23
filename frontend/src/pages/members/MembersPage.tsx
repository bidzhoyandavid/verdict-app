import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { ApiError } from '@/api/client'
import {
  type Member,
  useMembers,
  useResendInvite,
  useRevokeInvite,
  useSetMemberStatus,
  useTeams,
} from '@/api/org'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { InviteDialog } from './InviteDialog'
import { MemberDialog } from './MemberDialog'
import { type TeamDraft, TeamDialog } from './TeamDialog'

/** S2. Участники и роли: карточки команд и таблица участников. */
export function MembersPage() {
  const { t } = useTranslation()
  const members = useMembers()
  const teams = useTeams()
  const canManageMembers = usePermission('members.manage')
  const canManageTeams = usePermission('teams.manage')
  const resend = useResendInvite()
  const revoke = useRevokeInvite()
  const status = useSetMemberStatus()

  const [inviteOpen, setInviteOpen] = useState(false)
  const [teamDraft, setTeamDraft] = useState<TeamDraft | null>(null)
  const [member, setMember] = useState<Member | null>(null)

  if (!members.data || !teams.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const failure = [resend.error, revoke.error, status.error].find(
    (error) => error instanceof ApiError,
  ) as ApiError | undefined

  const teamName = (id: string) => teams.data.teams.find((team) => team.id === id)?.name ?? ''

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="font-serif text-2xl font-semibold">{t('nav.members')}</h1>
        <div className="flex gap-2">
          {canManageTeams ? (
            <Button
              variant="outline"
              onClick={() => setTeamDraft({ name: '', key: '', description: '', approverIds: [] })}
            >
              {t('teams.create')}
            </Button>
          ) : null}
          {canManageMembers ? (
            <Button onClick={() => setInviteOpen(true)}>{t('members.invite.title')}</Button>
          ) : null}
        </div>
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}

      <section className="space-y-3" aria-labelledby="teams-heading">
        <h2 id="teams-heading" className="text-sm font-medium text-muted-foreground">
          {t('teams.title')}
        </h2>
        {teams.data.teams.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('teams.emptyHint')}</p>
        ) : (
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {teams.data.teams.map((team) => (
              <li key={team.id}>
                <Card>
                  <CardContent className="space-y-1 p-4">
                    <Link
                      to={`/settings/teams/${team.id}`}
                      className="font-medium underline-offset-4 hover:underline"
                    >
                      {team.name}
                    </Link>
                    <p className="text-xs text-muted-foreground">
                      {t('teams.memberCount', { count: team.member_count })} ·{' '}
                      {t('teams.approverCount', { count: team.approver_ids.length })}
                    </p>
                  </CardContent>
                </Card>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="space-y-3" aria-labelledby="members-heading">
        <h2 id="members-heading" className="text-sm font-medium text-muted-foreground">
          {t('members.title')}
        </h2>
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full text-sm">
            <caption className="sr-only">{t('members.title')}</caption>
            <thead className="bg-muted/60 text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">
                  {t('members.name')}
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  {t('members.role')}
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  {t('members.teams')}
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  {t('members.state')}
                </th>
                {canManageMembers ? (
                  <th scope="col" className="px-3 py-2 font-medium">
                    {t('members.actions')}
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {members.data.members.map((row) => (
                <tr key={row.id} className="border-t border-border">
                  <td className="px-3 py-2">
                    <span className="block">{row.name || '—'}</span>
                    <span className="block text-xs text-muted-foreground">{row.email}</span>
                  </td>
                  <td className="px-3 py-2">{t(`roles.${row.role}`)}</td>
                  <td className="px-3 py-2">
                    {row.team_ids.map(teamName).filter(Boolean).join(', ') || '—'}
                  </td>
                  <td className="px-3 py-2">{t(`members.states.${row.state}`)}</td>
                  {canManageMembers ? (
                    <td className="space-x-1 px-3 py-2 whitespace-nowrap">
                      <Button size="xs" variant="outline" onClick={() => setMember(row)}>
                        {t('common.edit')}
                      </Button>
                      {row.state === 'invited' || row.state === 'invite_expired' ? (
                        <>
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={() => void resend.mutateAsync(row.id).catch(() => null)}
                          >
                            {t('members.resend')}
                          </Button>
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={() => void revoke.mutateAsync(row.id).catch(() => null)}
                          >
                            {t('members.revoke')}
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="xs"
                          variant="ghost"
                          onClick={() =>
                            void status
                              .mutateAsync({
                                userId: row.id,
                                disabled: row.state !== 'disabled',
                              })
                              .catch(() => null)
                          }
                        >
                          {row.state === 'disabled' ? t('members.enable') : t('members.disable')}
                        </Button>
                      )}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <InviteDialog open={inviteOpen} onOpenChange={setInviteOpen} teams={teams.data.teams} />
      <TeamDialog
        draft={teamDraft}
        onOpenChange={(open) => !open && setTeamDraft(null)}
        members={members.data.members}
      />
      <MemberDialog
        member={member}
        onOpenChange={(open) => !open && setMember(null)}
        teams={teams.data.teams}
      />
    </div>
  )
}
