import { expect, type Page, test } from '@playwright/test'

import { address, lastLetter, PASSWORD, pathFrom, RUN, verdict } from './helpers.ts'

/**
 * Критерий готовности этапа 1 (ТЗ 17.3): основатель заводит компанию →
 * владелец входит по письму → заполняет контекст → создаёт две команды →
 * приглашает аналитика и продакта → назначает аналитика одобряющим →
 * приглашённые входят и видят свои команды.
 *
 * Шаги идут по порядку и делят одну компанию, поэтому режим serial.
 */
test.describe('@stage1 основатель → владелец → участники', () => {
  test.describe.configure({ mode: 'serial' })

  const company = `E2E ${RUN}`
  const owner = address('owner')
  const analyst = address('analyst')
  const product = address('product')

  async function signIn(page: Page, email: string) {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(email)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  /** Карточка команды: ждём её заголовок, иначе клики попадают в список участников. */
  async function openTeam(page: Page, name: string) {
    await page.getByRole('link', { name }).click()
    await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible()
    return page.getByRole('main')
  }

  async function acceptInvite(page: Page, email: string, name: string) {
    const letter = await lastLetter(email)
    await page.goto(pathFrom(letter, '/invite'))
    await expect(page.getByText(`«${company}»`)).toBeVisible()
    await page.getByLabel('Имя').fill(name)
    await page.getByLabel('Новый пароль').fill(PASSWORD)
    await page.getByLabel('Повторите пароль').fill(PASSWORD)
    await page.getByRole('button', { name: 'Создать аккаунт и войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
    return letter
  }

  test('основатель заводит компанию, владелец входит по письму', async ({ page }) => {
    await verdict(
      'company',
      'create',
      '--name',
      company,
      '--owner-email',
      owner,
      '--owner-name',
      'Владелец',
    )

    const letter = await acceptInvite(page, owner, 'Ольга Владелец')
    expect(letter.subject).toContain('Verdict')

    await page.goto('/profile')
    await expect(page.getByRole('main')).toContainText('Владелец')
  })

  test('владелец заполняет контекст компании', async ({ page }) => {
    await signIn(page, owner)
    await page.getByRole('link', { name: 'Контекст компании' }).click()

    await page.getByLabel('Чем занимается компания').fill('Подписка на кофе, доставка по городу')
    await page.getByLabel('Особенности данных').fill('События в ClickHouse, заказы в PostgreSQL')
    await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(page.getByText('Сохранено.')).toBeVisible()

    // Контекст сохранён на сервере, а не только в форме.
    await page.reload()
    await expect(page.getByLabel('Чем занимается компания')).toHaveValue(
      'Подписка на кофе, доставка по городу',
    )
  })

  test('владелец создаёт две команды', async ({ page }) => {
    await signIn(page, owner)
    await page.getByRole('link', { name: 'Участники и роли' }).click()

    for (const name of ['Рост', 'Удержание']) {
      await page.getByRole('button', { name: '+ Команда' }).click()
      const dialog = page.getByRole('dialog')
      await dialog.getByLabel('Название').fill(name)
      await dialog.getByLabel('Описание').fill(`Команда «${name}»`)
      await dialog.getByRole('button', { name: 'Сохранить' }).click()
      await expect(dialog).toBeHidden()
      await expect(page.getByRole('link', { name })).toBeVisible()
    }
  })

  test('владелец приглашает аналитика и продакта', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/settings/members')

    for (const [email, role, team] of [
      [analyst, 'Аналитик', 'Рост'],
      [product, 'Продакт', 'Удержание'],
    ] as const) {
      await page.getByRole('button', { name: 'Пригласить' }).click()
      const dialog = page.getByRole('dialog')
      await dialog.getByLabel('Почты').fill(email)
      await dialog.getByLabel('Роль').selectOption({ label: role })
      await dialog.getByRole('checkbox', { name: team }).check()
      await dialog.getByRole('button', { name: 'Отправить' }).click()
      await expect(dialog).toBeHidden()
      await expect(page.getByRole('table')).toContainText(email)
    }

    await expect(page.getByRole('table')).toContainText('Приглашение отправлено')
  })

  test('владелец назначает аналитика одобряющим в команде «Рост»', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/settings/members')
    const card = await openTeam(page, 'Рост')

    await card.getByRole('button', { name: 'Изменить' }).click()
    const dialog = page.getByRole('dialog')
    // Приглашённый аналитик уже может одобрять: доступ к роли не ждёт входа.
    await dialog.getByRole('checkbox', { name: analyst }).check()
    await dialog.getByRole('button', { name: 'Сохранить' }).click()
    await expect(dialog).toBeHidden()

    await page.goto('/settings/members')
    await expect(page.getByText('1 одобряющих')).toBeVisible()
  })

  test('аналитик входит по письму и видит свою команду и отметку «одобряет»', async ({ page }) => {
    await acceptInvite(page, analyst, 'Анна Аналитик')

    await page.goto('/settings/members')
    // Только содержимое страницы: своё имя вошедшего есть и в боковом меню.
    const card = await openTeam(page, 'Рост')
    await expect(card.getByText('Анна Аналитик')).toBeVisible()
    await expect(card.getByText('Аналитик · одобряет')).toBeVisible()

    // Аналитик правит контекст компании, но не состав участников (раздел 16).
    await page.goto('/settings/context')
    await expect(page.getByRole('button', { name: 'Сохранить', exact: true })).toBeVisible()
    await page.goto('/settings/members')
    // Сначала дожидаемся самой таблицы: иначе «кнопки нет» верно и на пустой странице.
    await expect(page.getByRole('table')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Пригласить' })).toHaveCount(0)
  })

  test('продакт входит по письму и только смотрит', async ({ page }) => {
    await acceptInvite(page, product, 'Пётр Продакт')

    await page.goto('/settings/members')
    await expect(page.getByRole('link', { name: 'Удержание' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Пригласить' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '+ Команда' })).toHaveCount(0)

    await page.goto('/settings/context')
    await expect(page.getByLabel('Чем занимается компания')).toBeDisabled()

    // Сервер запрещает то же самое, а не только интерфейс (ТЗ 17.3).
    const refused = await page.request.post('/api/v1/members/invite', {
      data: { emails: [address('sneak')], role: 'owner', team_ids: [], locale: 'ru' },
      headers: { 'x-csrf-token': await csrf(page) },
    })
    expect(refused.status()).toBe(403)
  })

  test('владелец закрывает доступ продакту, тот больше не входит', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/settings/members')
    const row = page.getByRole('row').filter({ hasText: product })
    await row.getByRole('button', { name: 'Отключить' }).click()
    await expect(row).toContainText('Доступ закрыт')

    await page.getByRole('button', { name: 'Выйти', exact: true }).click()
    await expect(page).toHaveURL(/\/login$/)

    await page.getByLabel('Почта').fill(product)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(page).toHaveURL(/\/login$/)
  })
})

/** CSRF-токен лежит в cookie: небезопасные запросы без него API не принимает. */
async function csrf(page: Page): Promise<string> {
  const cookies = await page.context().cookies()
  return cookies.find((cookie) => cookie.name === 'verdict_csrf')?.value ?? ''
}
