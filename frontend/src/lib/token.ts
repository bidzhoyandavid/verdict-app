/**
 * Токен из ссылки в письме: он во фрагменте (`#token=…`), а не в пути.
 * Фрагмент не уходит на сервер, поэтому не попадает в журналы прокси и Referer.
 */
export function tokenFromHash(hash: string): string {
  const value = new URLSearchParams(hash.replace(/^#/, '')).get('token')
  return value ?? ''
}
