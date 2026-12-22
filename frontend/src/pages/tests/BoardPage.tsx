import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'

import { useMe } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useMemberName, useTeams } from '@/api/org'
import {
  type Card as TestCardRow,
  COLUMNS,
  screenOf,
  useBoard,
  useCreateIdea,
  useMoveTest,
} from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { dayOfTest, formatDay } from '@/lib/days'

/**
 * S6. Канбан тестов: семь колонок, карточки, фильтры команды, «Мои» и «Ждут меня».
 * Карточки двигаются сами по смене статуса; руками — только своя идея из
 * «Бэклога» в «Дизайн», остальное двигают действия на экранах теста.
 */
export function BoardPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const toDesign = useMoveTest('design')
  const [dragged, setDragged] = useState<string | null>(null)
  const [teamId, setTeamId] = useState('')
  const [mine, setMine] = useState(false)
  const [waiting, setWaiting] = useState(false)
  const [idea, setIdea] = useState(false)
  const board = useBoard({ teamId: teamId || undefined, mine, waiting })
  const teams = useTeams()
  const canManage = usePermission('tests.manage')

  if (!board.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  /** В дизайн без полной формы нельзя (S7): тогда — в форму, дописать её. */
  function startDesign(testId: string) {
    toDesign.mutate(testId, {
      onSuccess: () => void navigate(`/tests/${testId}`),
      onError: (error) => {
        if (error instanceof ApiError && error.code === 'test_form_incomplete') {
          void navigate(`/tests/${testId}/form`)
        }
      },
    })
  }

  const columns = board.data.columns
  const total = columns.reduce((sum, column) => sum + column.count, 0)

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="font-serif text-2xl font-semibold">{t('tests.title')}</h1>
        {canManage ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setIdea(true)}>
              {t('tests.addIdea')}
            </Button>
            <Button asChild>
              <Link to="/tests/new">{t('tests.add')}</Link>
            </Button>
          </div>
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

      {toDesign.error instanceof ApiError && toDesign.error.code !== 'test_form_incomplete' ? (
        <Alert>{toDesign.error.message}</Alert>
      ) : null}
      {total === 0 ? (
        <p className="text-sm text-muted-foreground">
          {t(teamId || mine || waiting ? 'tests.nothingFound' : 'tests.empty')}
        </p>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          {COLUMNS.map((name) => {
            const column = columns.find((item) => item.column === name)
            return (
              // Колонка — цель перетаскивания мышью; с клавиатуры ту же идею двигает
              // кнопка «В дизайн» на карточке, поэтому правило здесь не про доступность.
              // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
              <section
                key={name}
                aria-label={t(`tests.columns.${name}`)}
                className="space-y-2"
                onDragOver={(event) => {
                  if (name === 'design' && dragged) event.preventDefault()
                }}
                onDrop={(event) => {
                  event.preventDefault()
                  if (name === 'design' && dragged) startDesign(dragged)
                  setDragged(null)
                }}
              >
                <h2 className="text-sm font-medium text-muted-foreground">
                  {t(`tests.columns.${name}`)} · {column?.count ?? 0}
                </h2>
                <ul className="space-y-2">
                  {(column?.tests ?? []).map((card) => (
                    <li key={card.id}>
                      <BoardCard
                        card={card}
                        today={board.data.today}
                        onDrag={(dragging) => setDragged(dragging ? card.id : null)}
                        onDesign={() => startDesign(card.id)}
                      />
                    </li>
                  ))}
                </ul>
              </section>
            )
          })}
        </div>
      )}

      <IdeaDialog open={idea} onOpenChange={setIdea} />
    </div>
  )
}

function BoardCard({
  card,
  today,
  onDrag,
  onDesign,
}: {
  card: TestCardRow
  today: string
  onDrag: (dragging: boolean) => void
  onDesign: () => void
}) {
  const { t, i18n } = useTranslation()
  const me = useMe()
  const nameOf = useMemberName()
  // Двигать руками можно только свою идею: в дизайн её ведёт автор (S7).
  const movable = card.status === 'backlog' && card.author_id === me.data?.id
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
    <Card
      draggable={movable}
      onDragStart={movable ? () => onDrag(true) : undefined}
      onDragEnd={movable ? () => onDrag(false) : undefined}
      className={movable ? 'cursor-grab' : undefined}
    >
      <CardContent className="space-y-2 p-3">
        <Link to={screenOf(card)} className="block font-medium hover:underline">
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
        {movable ? (
          <Button size="sm" variant="outline" onClick={onDesign}>
            {t('tests.toDesign')}
          </Button>
        ) : null}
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

function IdeaDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const teams = useTeams()
  const create = useCreateIdea()
  const [name, setName] = useState('')
  const [teamId, setTeamId] = useState('')
  const [change, setChange] = useState('')

  const failure = create.error instanceof ApiError ? create.error : null
  const firstTeam = teams.data?.teams?.[0]?.id ?? ''

  function submit(event: React.FormEvent) {
    event.preventDefault()
    create.mutate(
      { name: name.trim(), team_id: teamId || firstTeam, change: change.trim() },
      {
        onSuccess: (created) => {
          onOpenChange(false)
          // Идея живёт в бэклоге: форму заполняют, когда до неё дойдут руки.
          void navigate(`/tests/${created.id}/form`)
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
              <select
                id="idea-team"
                className="h-9 w-full rounded-md border bg-background px-2 text-sm"
                value={teamId || firstTeam}
                onChange={(event) => setTeamId(event.target.value)}
              >
                {(teams.data?.teams ?? []).map((team) => (
                  <option key={team.id} value={team.id}>
                    {team.name}
                  </option>
                ))}
              </select>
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
