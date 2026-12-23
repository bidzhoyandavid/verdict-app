import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'

import { ApiError } from '@/api/client'
import { useMemberName, useTeams } from '@/api/org'
import { type Card as IdeaRow, useBoard, useCreateIdea } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { TeamSelect, useDefaultTeam } from './TeamSelect'
import { TestCode } from './TestTitle'

/**
 * Бэклог — отдельно от доски тестов: здесь идеи заводят, обсуждают с ассистентом
 * и либо делают тестом, либо отклоняют с причиной.
 */
export function BacklogPage() {
  const { t } = useTranslation()
  const [teamId, setTeamId] = useState('')
  const [mine, setMine] = useState(false)
  const [rejected, setRejected] = useState(false)
  const [adding, setAdding] = useState(false)
  const board = useBoard({ teamId: teamId || undefined, mine })
  const teams = useTeams()
  const canManage = usePermission('tests.manage')

  if (!board.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const all = board.data.columns.find((column) => column.column === 'backlog')?.tests ?? []
  const groups = {
    open: all.filter((idea) => !idea.rejected_at),
    rejected: all.filter((idea) => idea.rejected_at),
  }
  const ideas = rejected ? groups.rejected : groups.open

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <h1 className="font-serif text-2xl font-semibold">{t('nav.backlog')}</h1>
          <p className="text-sm text-muted-foreground">{t('tests.backlog.subtitle')}</p>
        </div>
        {canManage ? <Button onClick={() => setAdding(true)}>{t('tests.addIdea')}</Button> : null}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <fieldset className="flex gap-1" aria-label={t('tests.backlog.show')}>
          {(['open', 'rejected'] as const).map((group) => {
            const active = rejected === (group === 'rejected')
            return (
              <Button
                key={group}
                size="sm"
                variant={active ? 'default' : 'outline'}
                aria-pressed={active}
                onClick={() => setRejected(group === 'rejected')}
              >
                {t(`tests.backlog.groups.${group}`)} · {groups[group].length}
              </Button>
            )
          })}
        </fieldset>
        <select
          className="h-9 rounded-md border bg-background px-2 text-sm"
          value={teamId}
          onChange={(event) => setTeamId(event.target.value)}
          aria-label={t('tests.filters.team')}
        >
          <option value="">{t('tests.filters.allTeams')}</option>
          {(teams.data?.teams ?? []).map((team) => (
            <option key={team.id} value={team.id}>
              {team.name}
            </option>
          ))}
        </select>
        <Label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={mine}
            onChange={(event) => setMine(event.target.checked)}
          />
          {t('tests.filters.mine')}
        </Label>
      </div>

      {ideas.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {t(rejected ? 'tests.backlog.noRejected' : 'tests.backlog.empty')}
        </p>
      ) : (
        <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" aria-label={t('nav.backlog')}>
          {ideas.map((idea) => (
            <li key={idea.id}>
              <IdeaCard
                idea={idea}
                team={teams.data?.teams.find((team) => team.id === idea.team_id)?.name}
              />
            </li>
          ))}
        </ul>
      )}

      <IdeaDialog open={adding} onOpenChange={setAdding} />
    </div>
  )
}

function IdeaCard({ idea, team }: { idea: IdeaRow; team: string | undefined }) {
  const { t } = useTranslation()
  const nameOf = useMemberName()
  return (
    <Card className="h-full">
      <CardContent className="space-y-2 p-4">
        {idea.code ? <TestCode code={idea.code} /> : null}
        <Link to={`/tests/${idea.id}`} className="block font-medium hover:underline">
          {idea.name}
        </Link>
        {idea.change ? (
          <p className="line-clamp-3 text-sm text-muted-foreground">{idea.change}</p>
        ) : null}
        <p className="text-xs text-muted-foreground">
          {[team, idea.author_id ? t('tests.card.author', { name: nameOf(idea.author_id) }) : null]
            .filter(Boolean)
            .join(' · ')}
        </p>
        {idea.rejected_at ? (
          <p className="text-sm whitespace-pre-line">
            <span className="font-medium">{t('tests.backlog.reason')}:</span> {idea.rejected_reason}
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}

function IdeaDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const create = useCreateIdea()
  const [name, setName] = useState('')
  const [teamId, setTeamId] = useState('')
  const [change, setChange] = useState('')

  const failure = create.error instanceof ApiError ? create.error : null
  const firstTeam = useDefaultTeam()

  function submit(event: React.FormEvent) {
    event.preventDefault()
    create.mutate(
      { name: name.trim(), team_id: teamId || firstTeam, change: change.trim() },
      {
        onSuccess: (created) => {
          onOpenChange(false)
          // На экране идеи её обсуждают с ассистентом.
          void navigate(`/tests/${created.id}`)
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? (
        <DialogContent closeLabel={t('common.close')}>
          <DialogTitle>{t('tests.idea.title')}</DialogTitle>
          <DialogDescription>{t('tests.idea.hint')}</DialogDescription>
          <form className="space-y-4" onSubmit={submit}>
            {failure ? <Alert>{failure.message}</Alert> : null}
            <div className="space-y-2">
              <Label htmlFor="idea-name">{t('tests.form.name')}</Label>
              <Input
                id="idea-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                required
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="idea-team">{t('tests.form.team')}</Label>
              <TeamSelect id="idea-team" value={teamId || firstTeam} onChange={setTeamId} />
            </div>
            <div className="space-y-2">
              <Label htmlFor="idea-change">{t('tests.form.change')}</Label>
              <Input
                id="idea-change"
                value={change}
                onChange={(event) => setChange(event.target.value)}
              />
            </div>
            <Button type="submit" disabled={create.isPending || name.trim() === ''}>
              {t('tests.idea.save')}
            </Button>
          </form>
        </DialogContent>
      ) : null}
    </Dialog>
  )
}
