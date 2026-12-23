import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { useMe } from '@/api/auth'
import { useMemberName, useTeams } from '@/api/org'
import { type Card as TestCardRow, COLUMNS, useBoard } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { dayOfTest, formatDay } from '@/lib/days'
import { cn } from '@/lib/utils'

import { TestCode } from './TestTitle'

/** Цвет — в помощь глазу: колонку называет заголовок, поэтому на нём одном ничего не держится. */
const COLUMN_TONES: Record<(typeof COLUMNS)[number], string> = {
  design: 'border-t-primary',
  design_review: 'border-t-warning',
  development: 'border-t-sky-500',
  running: 'border-t-success',
  analysis: 'border-t-fuchsia-500',
  decision: 'border-t-foreground',
}

/**
 * S6. Канбан тестов: шесть колонок, карточки, фильтры команды, «Мои» и «Ждут меня».
 * Карточки двигаются сами по смене статуса. Идеи живут отдельно — в разделе
 * «Бэклог»: на доске только то, что уже стало тестом.
 */
export function BoardPage() {
  const { t } = useTranslation()
  const [teamId, setTeamId] = useState('')
  const [mine, setMine] = useState(false)
  const [waiting, setWaiting] = useState(false)
  const board = useBoard({ teamId: teamId || undefined, mine, waiting })
  const teams = useTeams()
  const canManage = usePermission('tests.manage')

  if (!board.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const columns = board.data.columns.filter((column) => column.column !== 'backlog')
  const total = columns.reduce((sum, column) => sum + column.count, 0)

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="font-serif text-2xl font-semibold">{t('tests.title')}</h1>
        {canManage ? (
          <Button asChild>
            <Link to="/tests/new">{t('tests.add')}</Link>
          </Button>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Label className="flex items-center gap-2 text-sm">
          {t('tests.filters.team')}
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
        </Label>
        <Label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={mine}
            onChange={(event) => setMine(event.target.checked)}
          />
          {t('tests.filters.mine')}
        </Label>
        <Label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={waiting}
            onChange={(event) => setWaiting(event.target.checked)}
          />
          {t('tests.filters.waiting')}
        </Label>
      </div>

      {total === 0 ? (
        <p className="text-sm text-muted-foreground">
          {t(teamId || mine || waiting ? 'tests.nothingFound' : 'tests.empty')}
        </p>
      ) : (
        <div className="flex gap-3 overflow-x-auto pb-3">
          {COLUMNS.map((name) => {
            const column = columns.find((item) => item.column === name)
            return (
              <section
                key={name}
                aria-label={t(`tests.columns.${name}`)}
                className={cn(
                  'min-w-40 flex-1 space-y-3 rounded-xl border border-t-4 bg-muted/60 p-3',
                  COLUMN_TONES[name],
                )}
              >
                <h2 className="text-sm font-semibold">
                  {t(`tests.columns.${name}`)} · {column?.count ?? 0}
                </h2>
                <ul className="space-y-2">
                  {(column?.tests ?? []).map((card) => (
                    <li key={card.id}>
                      <BoardCard card={card} today={board.data.today} />
                    </li>
                  ))}
                </ul>
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}

function BoardCard({ card, today }: { card: TestCardRow; today: string }) {
  const { t, i18n } = useTranslation()
  const me = useMe()
  const nameOf = useMemberName()
  const holder = card.waiting_on.length > 0

  /**
   * «У кого сейчас»: пул проверки, где взять может любой, — одной фразой;
   * иначе люди по именам: анализ, например, ведут и автор, и аналитик.
   */
  function heldBy(): string {
    if (card.turn === 'pool' && card.waiting_on.length > 1) return t('tests.card.pool')
    return card.waiting_on
      .map((userId) => (userId === me.data?.id ? t('tests.card.you') : nameOf(userId)))
      .join(', ')
  }

  return (
    <Card>
      <CardContent className="space-y-2 p-3">
        {card.code ? <TestCode code={card.code} /> : null}
        <Link to={`/tests/${card.id}`} className="block font-medium hover:underline">
          {card.name}
        </Link>
        <p className="text-xs text-muted-foreground">{t(`tests.statuses.${card.status}`)}</p>
        {card.author_id ? (
          <p className="text-xs text-muted-foreground">
            {t('tests.card.author', { name: nameOf(card.author_id) })}
          </p>
        ) : null}
        {holder ? (
          <p className="text-xs text-muted-foreground">
            {t('tests.card.holder', { name: heldBy() })}
          </p>
        ) : null}
        {card.status === 'running' && card.started_on && card.planned_stop ? (
          <RunProgress from={card.started_on} to={card.planned_stop} today={today} />
        ) : null}
        {card.planned_stop && card.status === 'running' ? (
          <p className="text-xs text-muted-foreground">
            {t('tests.card.stop', { date: formatDay(card.planned_stop, i18n.language) })}
          </p>
        ) : null}
        {card.change_pending ? (
          <p className="text-xs font-medium">{t('tests.card.changePending')}</p>
        ) : null}
        <p className={`text-xs ${card.overdue ? 'text-destructive' : 'text-muted-foreground'}`}>
          {t('tests.waiting', { count: card.waiting_days })}
        </p>
      </CardContent>
    </Card>
  )
}

/** Ход идущего теста — тот же, что на S10. */
function RunProgress({ from, to, today }: { from: string; to: string; today: string }) {
  const { t } = useTranslation()
  const { current, total } = dayOfTest(from, to, today)
  const label = t('tests.run.progress', { current, total })
  return (
    <div className="space-y-1">
      <p className="text-xs text-muted-foreground">{label}</p>
      <progress
        aria-label={label}
        max={total}
        value={current}
        className="h-1.5 w-full accent-primary"
      />
    </div>
  )
}
