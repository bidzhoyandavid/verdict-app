import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Member, useCreateTeam, useUpdateTeam } from '@/api/org'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

export interface TeamDraft {
  id?: string
  name: string
  /** Сокращение для номеров тестов: GR → GR-001. Пусто — подберёт сервер. */
  key: string
  description: string
  approverIds: string[]
}

/** Одобрять тесты может владелец или аналитик — и только действующий участник. */
export function approverCandidates(members: Member[]): Member[] {
  return members.filter((member) => member.role !== 'product' && member.state !== 'disabled')
}

/** S2b-1. Новая команда и правка команды: название, описание, одобряющие. */
export function TeamDialog({
  draft,
  onOpenChange,
  members,
}: {
  draft: TeamDraft | null
  onOpenChange: (open: boolean) => void
  members: Member[]
}) {
  const { t } = useTranslation()
  return (
    <Dialog open={draft !== null} onOpenChange={onOpenChange}>
      {draft ? (
        <DialogContent closeLabel={t('common.close')}>
          {/* Форма живёт, пока открыто окно: поля берут начальные значения из
              draft при монтировании, поэтому состояние не нужно синхронизировать. */}
          <TeamForm
            key={draft.id ?? 'new'}
            draft={draft}
            members={members}
            onDone={() => onOpenChange(false)}
          />
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

function TeamForm({
  draft,
  members,
  onDone,
}: {
  draft: TeamDraft
  members: Member[]
  onDone: () => void
}) {
  const { t } = useTranslation()
  const create = useCreateTeam()
  const update = useUpdateTeam()
  const [name, setName] = useState(draft.name)
  const [key, setKey] = useState(draft.key)
  const [description, setDescription] = useState(draft.description)
  const [approverIds, setApproverIds] = useState(draft.approverIds)

  const mutation = draft.id ? update : create
  const failure = mutation.error instanceof ApiError ? mutation.error : null
  const teamId = draft.id

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    const saved = teamId
      ? await update
          .mutateAsync({ teamId, name, key, description, approver_ids: approverIds })
          .then(() => true)
          .catch(() => false)
      : await create
          .mutateAsync({ name, key, description, approver_ids: approverIds })
          .then(() => true)
          .catch(() => false)
    if (saved) onDone()
  }

  return (
    <>
      <DialogTitle>{teamId ? t('teams.edit') : t('teams.create')}</DialogTitle>
      <DialogDescription>{t('teams.approversHint')}</DialogDescription>
      <form className="mt-4 space-y-4" onSubmit={submit} noValidate>
        {failure ? <Alert>{failure.message}</Alert> : null}
        <div className="space-y-1.5">
          <Label htmlFor="team-name">{t('teams.name')}</Label>
          <Input id="team-name" value={name} onChange={(event) => setName(event.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="team-key">{t('teams.key')}</Label>
          <Input
            id="team-key"
            className="w-28 font-mono uppercase"
            maxLength={5}
            value={key}
            onChange={(event) => setKey(event.target.value.toUpperCase())}
            aria-describedby="team-key-hint"
          />
          <p id="team-key-hint" className="text-xs text-muted-foreground">
            {t(teamId ? 'teams.keyEditHint' : 'teams.keyHint', { key: key || 'GR' })}
          </p>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="team-description">{t('teams.description')}</Label>
          <Textarea
            id="team-description"
            rows={3}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            aria-describedby="team-description-hint"
          />
          <p id="team-description-hint" className="text-xs text-muted-foreground">
            {t('teams.descriptionHint')}
          </p>
        </div>
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">{t('teams.approvers')}</legend>
          {approverCandidates(members).map((member) => (
            <label key={member.id} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={approverIds.includes(member.id)}
                onChange={(event) =>
                  setApproverIds((current) =>
                    event.target.checked
                      ? [...current, member.id]
                      : current.filter((id) => id !== member.id),
                  )
                }
              />
              {member.name || member.email}
            </label>
          ))}
        </fieldset>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onDone}>
            {t('common.cancel')}
          </Button>
          <Button
            type="submit"
            disabled={mutation.isPending || name.trim() === '' || (!!teamId && key.trim() === '')}
          >
            {t('common.save')}
          </Button>
        </div>
      </form>
    </>
  )
}
