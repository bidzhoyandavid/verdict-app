import { type Browser, expect, type Page, test } from '@playwright/test'

import {
  address,
  closeOpened,
  lastLetter,
  openPage,
  PASSWORD,
  pathFrom,
  RUN,
  verdict,
  WAREHOUSE,
} from './helpers.ts'

/**
 * Критерий готовности этапа 6 (ТЗ 17.8): одобренный тест проходит «Разработка →
 * Идёт → Пора анализировать» по дате; продление — новая версия и подпись
 * аналитика; досрочная остановка — только с причиной.
 *
 * Время прогон не подменяет: «сегодня» сдвигает пояс компании. Тест запускают,
 * пока компания живёт в Паго-Паго (UTC−11), и просят остановку на завтра. Пока
 * просьба ждёт, компания переезжает на Киритимати (UTC+14) — там завтра уже
 * наступило, и подпись аналитика сразу переводит тест в «Пора анализировать».
 */
test.describe('@stage6 разработка и тест идёт', () => {
  test.afterEach(closeOpened)
  test.describe.configure({ mode: 'serial' })

  const company = `E2E LAUNCH ${RUN}`
  const owner = address('launch-owner')
  const analyst = address('launch-analyst')
  const product = address('launch-product')
  const EXTENDED = `Подсказки в корзине ${RUN}`
  const STOPPED = `Новый чекаут ${RUN}`
  const WEST = 'Pacific/Pago_Pago'
  const EAST = 'Pacific/Kiritimati'

  const METRIC_SQL = [
    'SELECT u.id AS unit_id,',
    '       (count(o.id) > 0)::int AS value',
    'FROM shop.users AS u',
    'LEFT JOIN shop.orders AS o',
    '  ON o.user_id = u.id AND o.created_at >= {start} AND o.created_at < {end}',
    'WHERE u.created_at >= {start} AND u.created_at < {end}',
    'GROUP BY u.id',
  ].join('\n')

  /** День в поясе — так его видит сервер; браузер и Node живут в своём. */
  function dayIn(zone: string, shift = 0): string {
    const today = new Intl.DateTimeFormat('en-CA', { timeZone: zone }).format(new Date())
    const date = new Date(`${today}T00:00:00Z`)
    date.setUTCDate(date.getUTCDate() + shift)
    return date.toISOString().slice(0, 10)
  }

  async function signIn(page: Page, email: string) {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(email)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  async function acceptInvite(page: Page, email: string, name: string) {
    const letter = await lastLetter(email, { subject: 'Приглашение' })
    await page.goto(pathFrom(letter, '/invite'))
    await page.getByLabel('Имя').fill(name)
    await page.getByLabel('Новый пароль').fill(PASSWORD)
    await page.getByLabel('Повторите пароль').fill(PASSWORD)
    await page.getByRole('button', { name: 'Создать аккаунт и войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  async function openTest(page: Page, name: string, { waiting = false } = {}) {
    await page.goto('/tests')
    if (waiting) await page.getByLabel('Ждут меня').check()
    await page.getByRole('link', { name }).click()
    await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
  }

  async function setTimezone(page: Page, zone: string) {
    await page.goto('/settings/context')
    await page.getByLabel('Часовой пояс компании').selectOption(zone)
    await page.getByRole('button', { name: 'Сохранить пояс' }).click()
    await expect(page.getByText('Сохранено.')).toBeVisible()
  }

  async function asUser(browser: Browser, email: string): Promise<Page> {
    const page = await openPage(browser)
    await signIn(page, email)
    return page
  }

  /** Продакт заполняет план и отправляет аналитику — тем же путём, что на этапе 5. */
  async function design(page: Page, name: string) {
    await page.goto('/tests/new/form')
    await page.getByLabel('Название').fill(name)
    await page.getByLabel('Команда').selectOption({ label: 'Рост' })
    await page.getByLabel('Что меняем').fill('Подсказки сопутствующих товаров')
    await page.getByLabel('Гипотеза своими словами').fill('Подсказки — больше заказов')
    await page.getByLabel('Главная метрика').selectOption({ label: 'Конверсия в заказ' })
    await page.getByRole('button', { name: 'Дальше: уточнения ассистента' }).click()
    await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()

    await page.getByLabel('Единица рандомизации').selectOption({ label: 'Пользователь' })
    await page.getByLabel('Ожидаемый эффект').fill('0.1')
    await page.getByLabel('Число вариантов').fill('2')
    await page.getByLabel('Базовое значение').fill('0.5')
    await page.getByLabel('Единиц в день').fill('5000')
    await page.getByLabel('Ограничители').fill('Отмены заказов')
    await page.getByLabel('Исключения').fill('Сотрудники')
    await page.getByRole('button', { name: 'Сохранить и пересчитать' }).click()
    await expect(page.getByLabel('Предрасчёт')).toContainText('Выборка всего')

    await page.getByRole('button', { name: 'Отправить аналитику' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: 'Отправить на проверку' }).click()
    await expect(page).toHaveURL(/\/tests$/)
  }

  async function approve(page: Page, name: string) {
    await openTest(page, name, { waiting: true })
    await page.getByRole('button', { name: 'Взять в работу' }).click()
    await expect(page.getByText('Проверку ведёте вы.')).toBeVisible()
    await page.getByRole('button', { name: 'Одобрить дизайн' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Одобрить дизайн' }).click()
    await expect(page).toHaveURL(/\/tests$/)
    const column = page.getByRole('region', { name: 'Разработка' })
    await expect(column.getByRole('link', { name })).toBeVisible()
  }

  test('владелец готовит компанию и переносит её в Паго-Паго', async ({ page }) => {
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
    await acceptInvite(page, owner, 'Ольга Владелец')
    await setTimezone(page, WEST)

    await page.goto('/settings/connections')
    await page.getByRole('main').getByRole('button', { name: 'Добавить подключение' }).click()
    const connection = page.getByRole('dialog')
    await connection.getByLabel('Название').fill('Витрина заказов')
    await connection.getByLabel('Хост').fill(WAREHOUSE.host)
    await connection.getByLabel('Порт').fill(WAREHOUSE.port)
    await connection.getByLabel('База').fill(WAREHOUSE.database)
    await connection.getByLabel('Пользователь').fill(WAREHOUSE.username)
    await connection.getByLabel('Пароль', { exact: true }).fill(WAREHOUSE.secret)
    await connection.getByRole('button', { name: 'Тест подключения' }).click()
    await expect(connection.getByText('Права только на чтение')).toBeVisible({ timeout: 30_000 })
    await connection.getByRole('button', { name: 'Сохранить' }).click()
    await expect(connection).toBeHidden()

    await page.getByRole('main').getByRole('button', { name: 'Видимые таблицы' }).click()
    const tables = page.getByRole('dialog')
    await tables.getByRole('checkbox', { name: 'shop.orders' }).check()
    await tables.getByRole('checkbox', { name: 'shop.users' }).check()
    await tables.getByRole('button', { name: 'Сохранить' }).click()
    await expect(tables).toBeHidden()

    await page.goto('/settings/members')
    await page.getByRole('button', { name: '+ Команда' }).click()
    const team = page.getByRole('dialog')
    await team.getByLabel('Название').fill('Рост')
    await team.getByRole('button', { name: 'Сохранить' }).click()
    await expect(team).toBeHidden()

    for (const [email, role] of [
      [analyst, 'Аналитик'],
      [product, 'Продакт'],
    ] as const) {
      await page.getByRole('button', { name: 'Пригласить' }).click()
      const invite = page.getByRole('dialog')
      await invite.getByLabel('Почты').fill(email)
      await invite.getByLabel('Роль').selectOption({ label: role })
      await invite.getByRole('checkbox', { name: 'Рост' }).check()
      await invite.getByRole('button', { name: 'Отправить' }).click()
      await expect(invite).toBeHidden()
    }

    await page.getByRole('link', { name: 'Рост' }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Рост' })).toBeVisible()
    await page.getByRole('main').getByRole('button', { name: 'Изменить' }).click()
    const approvers = page.getByRole('dialog')
    await approvers.getByRole('checkbox', { name: analyst }).check()
    await approvers.getByRole('button', { name: 'Сохранить' }).click()
    await expect(approvers).toBeHidden()

    await page.goto('/settings/metrics')
    const main = page.getByRole('main')
    await main.getByRole('button', { name: 'Добавить метрику' }).click()
    const metric = page.getByRole('dialog')
    await metric.getByLabel('Название').fill('Конверсия в заказ')
    await metric.getByLabel('Единица').selectOption({ label: 'Пользователь' })
    await metric.getByLabel('Тип').selectOption({ label: 'Доля' })
    await metric.getByLabel('Хорошо — это').selectOption({ label: 'выше' })
    await metric.getByLabel('Определение').fill('Доля пользователей с заказом')
    await metric.getByRole('button', { name: 'Сохранить' }).click()
    await expect(metric).toBeHidden()
    await main.getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')
    await card.getByLabel('Эталонный SQL').fill(METRIC_SQL)
    await card.getByRole('button', { name: 'Сохранить версию SQL' }).click()
    await expect(card.getByText('Версия 1')).toBeVisible()
  })

  test('аналитик подписывает SQL метрики, продакт отправляет два теста', async ({ browser }) => {
    const analystPage = await openPage(browser)
    await acceptInvite(analystPage, analyst, 'Анна Аналитик')
    await analystPage.goto('/settings/metrics')
    await analystPage.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = analystPage.getByRole('dialog')
    await card.getByRole('button', { name: 'Проверить на данных' }).click()
    await card.getByRole('button', { name: 'Оценить и выполнить' }).click()
    await card.getByRole('button', { name: 'Отметить SQL проверенным' }).click({ timeout: 60_000 })
    await expect(card.getByText('Версия отмечена проверенной.')).toBeVisible()

    const productPage = await openPage(browser)
    await acceptInvite(productPage, product, 'Пётр Продакт')
    await design(productPage, EXTENDED)
    await design(productPage, STOPPED)
  })

  test('аналитик одобряет оба дизайна', async ({ page }) => {
    await signIn(page, analyst)
    await approve(page, EXTENDED)
    await approve(page, STOPPED)
  })

  test('продакт пишет задачу, копирует её, сдвигает и отмечает запуск', async ({
    page,
    context,
  }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await signIn(page, product)
    await openTest(page, EXTENDED, { waiting: true })

    // Модель в прогоне записана под дизайн: задачу пишет человек.
    await page.getByLabel('Ключ флага').fill('cart-hints')
    await page.getByLabel('Что сделать').fill('Показать подсказки в корзине варианту B')
    await page.getByLabel('Логирование').fill('exposure: user_id, variant, ts')
    await page.getByLabel('Критерии готовности').fill('Флаг выключается без релиза')
    await page.getByRole('button', { name: 'Сохранить задачу' }).click()
    await page.getByRole('button', { name: 'Скопировать' }).click()
    await expect(page.getByText('Скопировано.')).toBeVisible()
    // В e2e нет типов DOM: в браузере буфер обмена есть, Node о нём не знает.
    type WithClipboard = { clipboard: { readText: () => Promise<string> } }
    const copied = await page.evaluate(() =>
      (navigator as unknown as WithClipboard).clipboard.readText(),
    )
    expect(copied).toContain('Показать подсказки в корзине варианту B')
    expect(copied).toContain('cart-hints')

    // До запуска дата запуска сдвигается сразу, без подписи.
    await page.getByRole('button', { name: 'Изменить даты' }).click()
    const move = page.getByRole('dialog')
    await move.getByLabel('Плановая дата запуска').fill(dayIn(WEST, 3))
    await move.getByLabel('Причина').fill('Релиз сдвинулся')
    await move.getByRole('button', { name: 'Применить' }).click()
    await expect(move).toBeHidden()

    // Запустили всё же сегодня: факт важнее плана.
    await page.getByRole('button', { name: 'Отметить запуск' }).click()
    const launch = page.getByRole('dialog')
    await expect(launch.getByLabel('Дата запуска')).toHaveValue(dayIn(WEST))
    await launch.getByRole('button', { name: 'Тест запущен' }).click()
    await expect(page.getByText(/^День 1 из \d+$/)).toBeVisible()
    await expect(page.getByText(/Не делайте выводов до даты остановки/)).toBeVisible()

    await page.goto('/tests')
    const running = page.getByRole('region', { name: 'Идёт' })
    await expect(running.getByRole('link', { name: EXTENDED })).toBeVisible()
    await expect(running.getByText(/^День 1 из \d+$/)).toBeVisible()
  })

  test('продакт просит остановить завтра: нужна подпись аналитика', async ({ page }) => {
    await signIn(page, product)
    await openTest(page, EXTENDED)

    await page.getByRole('button', { name: 'Изменить даты' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Новая дата остановки').fill(dayIn(WEST, 1))
    await expect(dialog.getByText('Срок: 1 день')).toBeVisible()
    await expect(dialog.getByRole('row', { name: /^Срок теста, дней — 1$/ })).toBeVisible()
    await expect(dialog.getByText(/уйдёт на одобрение/)).toBeVisible()
    await dialog.getByLabel('Причина').fill('Эффект уже не нужен, хватит дня')
    await dialog.getByRole('button', { name: 'Отправить на одобрение' }).click()
    await expect(dialog).toBeHidden()

    // Пока просьба ждёт, действует прежний план, вторую не начать.
    await expect(page.getByText(/ждёт решения аналитика/)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Изменить даты' })).toBeDisabled()
    await page.goto('/tests')
    const running = page.getByRole('region', { name: 'Идёт' })
    await expect(running.getByText('Изменение плана ждёт решения')).toBeVisible()

    const letter = await lastLetter(analyst, { subject: 'Просят изменить план' })
    expect(letter.text).toContain(EXTENDED)
  })

  test('досрочная остановка без причины невозможна', async ({ page }) => {
    await signIn(page, product)
    await openTest(page, STOPPED, { waiting: true })
    await page.getByRole('button', { name: 'Отметить запуск' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Тест запущен' }).click()
    await expect(page.getByText(/^День 1 из \d+$/)).toBeVisible()

    await page.getByRole('button', { name: 'Остановить досрочно' }).click()
    const dialog = page.getByRole('dialog')
    const confirm = dialog.getByRole('button', { name: 'Остановить тест' })
    await dialog.getByLabel('Сбой или вред').check()
    await expect(confirm).toBeDisabled()
    await dialog.getByLabel('Подробности').fill('Падает оплата на Android')
    await confirm.click()
    await expect(dialog).toBeHidden()
    await expect(page.getByText('Падает оплата на Android')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Остановить досрочно' })).toBeHidden()

    // Сервер запрещает то же самое, а не только интерфейс: причину не обойти.
    const cookies = await page.context().cookies()
    const csrf = cookies.find((cookie) => cookie.name === 'verdict_csrf')?.value ?? ''
    const testId = new URL(page.url()).pathname.split('/').at(-1)
    const refused = await page.request.post(`/api/v1/tests/${testId}/stop`, {
      data: { reason: 'harm', details: '' },
      headers: { 'x-csrf-token': csrf },
    })
    expect(refused.status()).toBeGreaterThanOrEqual(400)

    const letter = await lastLetter(analyst, { subject: 'Тест остановлен досрочно' })
    expect(letter.text).toContain(STOPPED)
  })

  test('компания переезжает на восток, аналитик подписывает — пора анализировать', async ({
    page,
    browser,
  }) => {
    const ownerPage = await asUser(browser, owner)
    await setTimezone(ownerPage, EAST)

    await signIn(page, analyst)
    await openTest(page, EXTENDED, { waiting: true })
    const request = page.getByRole('region', { name: 'Ждёт решения' })
    await expect(request.getByText(/Пётр Продакт просит изменить план/)).toBeVisible()
    await expect(request.getByText('Эффект уже не нужен, хватит дня')).toBeVisible()
    await request.getByRole('button', { name: 'Одобрить изменение' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Одобрить изменение' }).click()

    await expect(page.getByText('Срок теста вышел: пора анализировать.')).toBeVisible()
    await expect(page.getByText(/Версия \d+ → \d+: одобрено/)).toBeVisible()
    await page.goto('/tests')
    const analysis = page.getByRole('region', { name: 'Анализ' })
    await expect(analysis.getByRole('link', { name: EXTENDED })).toBeVisible()

    const letter = await lastLetter(product, { subject: 'Пора анализировать' })
    expect(letter.text).toContain(EXTENDED)
  })
})
