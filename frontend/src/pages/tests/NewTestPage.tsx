import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'

import { ApiError } from '@/api/client'
import { useTeams } from '@/api/org'
import { useStartTest } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { TeamSelect, useDefaultTeam } from './TeamSelect'

/**
 * S7. Новый тест начинается с разговора: продакт рассказывает идею своими
 * словами, а форму и план заполняет ассистент. Форма — для тех, кому так быстрее.
 */
export function NewTestPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const teams = useTeams()
  const start = useStartTest()
  const canManage = usePermission('tests.manage')
  const defaultTeam = useDefaultTeam()
  const [teamId, setTeamId] = useState('')
  const [text, setText] = useState('')

  const failure = start.error instanceof ApiError ? start.error : null
  const noTeams = teams.data?.teams.length === 0
  const team = teamId || defaultTeam
  const ready = text.trim() !== '' && team !== '' && !start.isPending

  function submit(event: React.SyntheticEvent) {
    event.preventDefault()
    if (!ready) return
    start.mutate(
      { team_id: team, text: text.trim() },
      { onSuccess: (created) => void navigate(`/tests/${created.id}`) },
    )
  }

  return (
    <div className="mx-auto max-w-2xl space-y-6 p-6">
      <div className="space-y-1">
        <h1 className="font-serif text-2xl font-semibold">{t('tests.start.title')}</h1>
        <p className="text-sm text-muted-foreground">{t('tests.start.hint')}</p>
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}
      {noTeams ? (
        <Alert>
          {t('tests.start.noTeams')}{' '}
          <Link to="/settings/members" className="underline">
            {t('nav.members')}
          </Link>
        </Alert>
      ) : null}

      {canManage ? (
        <form className="space-y-4" onSubmit={submit}>
          <div className="space-y-2">
            <Label htmlFor="story">{t('tests.start.story')}</Label>
            <Textarea
              id="story"
              rows={7}
              maxLength={8000}
              placeholder={t('tests.start.example')}
              value={text}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) submit(event)
              }}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="team">{t('tests.form.team')}</Label>
            <TeamSelect id="team" value={team} onChange={setTeamId} />
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <Button type="submit" disabled={!ready}>
              {t('tests.start.submit')}
            </Button>
            <Link to="/tests/new/form" className="text-sm text-muted-foreground underline">
              {t('tests.start.manual')}
            </Link>
          </div>
        </form>
      ) : null}

      <ol className="list-decimal space-y-1 pl-5 text-sm text-muted-foreground">
        {(['ask', 'plan', 'review'] as const).map((step) => (
          <li key={step}>{t(`tests.start.next.${step}`)}</li>
        ))}
      </ol>
    </div>
  )
}
