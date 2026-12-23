import { useMe } from '@/api/auth'
import { useMembers, useTeams } from '@/api/org'

/**
 * Команда по умолчанию — своя: от неё номер теста и кто его проверяет. Не
 * состоит ни в одной — первая по списку.
 */
export function useDefaultTeam(): string {
  const teams = useTeams()
  const members = useMembers()
  const me = useMe()
  const mine = members.data?.members.find((member) => member.id === me.data?.id)?.team_ids ?? []
  const list = teams.data?.teams ?? []
  return (list.find((team) => mine.includes(team.id)) ?? list[0])?.id ?? ''
}

export function TeamSelect({
  id,
  value,
  onChange,
}: {
  id: string
  value: string
  onChange: (teamId: string) => void
}) {
  const teams = useTeams()
  return (
    <select
      id={id}
      className="h-9 w-full rounded-md border bg-background px-2 text-sm"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {(teams.data?.teams ?? []).map((team) => (
        <option key={team.id} value={team.id}>
          {team.name}
        </option>
      ))}
    </select>
  )
}
