import { useMe } from '@/api/auth'

/**
 * Права приходят в `/auth/me` (матрица раздела 16 считается на бэкенде).
 * Фронт только прячет кнопки: запрет всё равно проверяет сервер.
 */
export type Permission =
  | 'company.view'
  | 'members.manage'
  | 'teams.manage'
  | 'company.context.edit'
  | 'connections.manage'
  | 'query.confirm'
  | 'catalog.manage'
  | 'catalog.propose'
  | 'catalog.verify'
  | 'tests.manage'
  | 'tests.view'
  | 'tests.review'
  | 'analysis.run'
  | 'analysis.confirm_deviations'

export function usePermission(permission: Permission): boolean {
  const me = useMe()
  return me.data?.permissions.includes(permission) ?? false
}
