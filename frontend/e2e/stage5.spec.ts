import { expect, type Page, test } from '@playwright/test'

import { address, lastLetter, PASSWORD, pathFrom, RUN, verdict, WAREHOUSE } from './helpers.ts'

/**
 * Критерий готовности этапа 5 (ТЗ 17.7): продакт отправляет дизайн → аналитик
 * берёт, меняет параметр и SQL, возвращает → продакт правит и отправляет снова
 * тому же аналитику → аналитик одобряет, версия заморожена.
 *
 * Письма, воркер и демо-витрина настоящие: базовое значение в плане — ответ
 * запроса аналитика, а не число из теста.
 *
 * Шаги идут по порядку и делят одну компанию, поэтому режим serial.
 */
test.describe('@stage5 проверка дизайна', () => {
  test.describe.configure({ mode: 'serial' })

  const company = `E2E REVIEW ${RUN}`
  const owner = address('review-owner')
  const analyst = address('review-analyst')
  const product = address('review-product')
  const TEST_NAME = `Бесплатная доставка ${RUN}`

  const conversionSql = (condition: string) =>
    [
      'SELECT count(DISTINCT u.id) AS units,',
      '       count(DISTINCT o.user_id)::float8 / nullif(count(DISTINCT u.id), 0) AS value',
      'FROM shop.users AS u',
      'LEFT JOIN shop.orders AS o',
      `  ON o.user_id = u.id${condition} AND o.created_at >= {start} AND o.created_at < {end}`,
      'WHERE u.created_at >= {start} AND u.created_at < {end}',
    ].join('\n')
  const METRIC_SQL = conversionSql('')
  // Аналитик сужает метрику до крупных заказов: базовое значение станет другим.
  const ANALYST_SQL = conversionSql(' AND o.amount >= 95')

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

  /** Открыть тест с доски под фильтром «Ждут меня»: ход должен быть за вошедшим. */
  async function openWaiting(page: Page) {
    await page.goto('/tests')
    await page.getByLabel('Ждут меня').check()
    await page.getByRole('link', { name: TEST_NAME }).click()
    await expect(page.getByRole('heading', { level: 1, name: TEST_NAME })).toBeVisible()
  }

  test('владелец готовит витрину, команду с одобряющим и метрику', async ({ page }) => {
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

  test('аналитик входит: до этого отправить тест было бы некому', async ({ page }) => {
    await acceptInvite(page, analyst, 'Анна Аналитик')
    await page.goto('/tests')
    await page.getByLabel('Ждут меня').check()
    await expect(page.getByText('По этим фильтрам тестов нет.')).toBeVisible()
  })

  test('продакт заполняет план и отправляет аналитику', async ({ page }) => {
    await acceptInvite(page, product, 'Пётр Продакт')
    await page.goto('/tests/new')
    await page.getByLabel('Название').fill(TEST_NAME)
    await page.getByLabel('Команда').selectOption({ label: 'Рост' })
    await page.getByLabel('Что меняем').fill('Доставка бесплатна от одного заказа')
    await page.getByLabel('Гипотеза своими словами').fill('Бесплатно — значит заказов больше')
    await page.getByLabel('Главная метрика').selectOption({ label: 'Конверсия в заказ' })
    await page.getByRole('button', { name: 'Дальше: уточнения ассистента' }).click()
    await expect(page.getByRole('heading', { level: 1, name: TEST_NAME })).toBeVisible()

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
    await expect(dialog.getByText('План готов к проверке.')).toBeVisible()
    await dialog.getByLabel('Комментарий аналитику').fill('Посмотрите базовое значение')
    await dialog.getByRole('button', { name: 'Отправить на проверку' }).click()

    await expect(page).toHaveURL(/\/tests$/)
    const column = page.getByRole('region', { name: 'Проверка дизайна' })
    await expect(column.getByRole('link', { name: TEST_NAME })).toBeVisible()
  })

  test('аналитик берёт проверку, меняет эффект и SQL, возвращает', async ({ page }) => {
    const letter = await lastLetter(analyst, { subject: 'Нужна проверка дизайна' })
    expect(letter.text).toContain(TEST_NAME)

    await signIn(page, analyst)
    await openWaiting(page)

    await expect(page.getByText('Посмотрите базовое значение')).toBeVisible()
    await expect(page.getByText(/Мешает одобрить: у главной метрики нет/)).toBeVisible()
    await expect(page.getByLabel('Ожидаемый эффект')).toBeDisabled()
    await page.getByRole('button', { name: 'Взять в работу' }).click()
    await expect(page.getByText('Проверку ведёте вы.')).toBeVisible()

    await page.getByLabel('Ожидаемый эффект').fill('0.2')
    await page.getByRole('button', { name: 'Сохранить и пересчитать' }).click()
    const changes = page.getByRole('region', { name: 'Что изменил аналитик' })
    await expect(changes.getByRole('row', { name: 'Ожидаемый эффект 0.1 0.2' })).toBeVisible()

    // SQL метрики подставлен сам: аналитик правит его, а не пишет с нуля.
    await page.getByRole('button', { name: 'Изменить SQL' }).click()
    await expect(page.getByLabel('SQL', { exact: true })).toHaveValue(METRIC_SQL)
    await page.getByLabel('SQL', { exact: true }).fill(ANALYST_SQL)
    await page.getByRole('button', { name: 'Оценить и выполнить' }).click()
    const run = page.getByRole('region', { name: 'Последний запрос' })
    await run.getByRole('button', { name: 'Применить к плану' }).click({ timeout: 60_000 })
    await expect(run.getByText('Числа этого запроса уже в плане.')).toBeVisible()
    await expect(page.getByLabel('Базовое значение')).not.toHaveValue('0.5')
    await expect(changes.getByRole('row', { name: /^Базовое значение 0.5 0\.\d+/ })).toBeVisible()

    await run.getByRole('button', { name: 'Сохранить в библиотеку' }).click()
    await run.getByLabel('Название').fill(`Крупные заказы ${RUN}`)
    await run.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(run.getByText(/со статусом «предложен»/)).toBeVisible()

    await page.getByRole('button', { name: 'Вернуть с комментарием' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Что исправить').fill('Добавьте критерий решения')
    await dialog.getByLabel('Критерий решения').check()
    await dialog.getByRole('button', { name: 'Вернуть', exact: true }).click()
    await expect(page).toHaveURL(/\/tests$/)
    const column = page.getByRole('region', { name: 'Дизайн', exact: true })
    await expect(column.getByText('Сейчас у: Пётр Продакт')).toBeVisible()
  })

  test('продакт видит правки, исправляет и отправляет тому же аналитику', async ({ page }) => {
    const letter = await lastLetter(product, { subject: 'Дизайн возвращён' })
    expect(letter.text).toContain('Добавьте критерий решения')

    await signIn(page, product)
    await openWaiting(page)
    await expect(page.getByText('Анна Аналитик просит доработать дизайн')).toBeVisible()
    await expect(page.getByText('Добавьте критерий решения')).toBeVisible()
    await expect(page.getByRole('region', { name: 'Что изменил аналитик' })).toContainText(
      'Запрос базовых значений',
    )

    await page.getByLabel('Критерий решения').fill('Выкатываем при значимом росте')
    await page.getByRole('button', { name: 'Сохранить и пересчитать' }).click()
    await expect(page.getByRole('button', { name: 'Сохранить и пересчитать' })).toBeDisabled()

    await page.getByRole('button', { name: 'Отправить аналитику' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText(/тому же аналитику: Анна Аналитик/)).toBeVisible()
    await dialog.getByRole('button', { name: 'Отправить на проверку' }).click()
    await expect(page).toHaveURL(/\/tests$/)
    const column = page.getByRole('region', { name: 'Проверка дизайна' })
    await expect(column.getByText('Сейчас у: Анна Аналитик')).toBeVisible()
  })

  test('аналитик подписывает SQL метрики и одобряет дизайн', async ({ page }) => {
    await signIn(page, analyst)
    await openWaiting(page)
    await page.getByRole('button', { name: 'Взять в работу' }).click()

    await page.getByRole('button', { name: 'Одобрить дизайн' }).click()
    const refused = page.getByRole('dialog')
    await expect(refused.getByText(/сначала проверьте его в каталоге/)).toBeVisible()
    await expect(refused.getByRole('button', { name: 'Одобрить дизайн' })).toBeDisabled()
    await refused.getByRole('button', { name: 'Отмена' }).click()

    await page.getByRole('link', { name: 'Открыть каталог метрик' }).click()
    await page.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')
    await card.getByRole('button', { name: 'Проверить на данных' }).click()
    await card.getByRole('button', { name: 'Оценить и выполнить' }).click()
    await card.getByRole('button', { name: 'Отметить SQL проверенным' }).click({ timeout: 60_000 })
    await expect(card.getByText('Версия отмечена проверенной.')).toBeVisible()

    // Назад без перезагрузки: запрет должен сняться сразу.
    await page.goBack()
    await expect(page.getByRole('heading', { level: 1, name: TEST_NAME })).toBeVisible()
    await expect(page.getByText(/Мешает одобрить/)).toBeHidden()
    await page.getByRole('button', { name: 'Одобрить дизайн' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('button', { name: 'Одобрить дизайн' }).click()

    await expect(page).toHaveURL(/\/tests$/)
    const column = page.getByRole('region', { name: 'Разработка' })
    await expect(column.getByRole('link', { name: TEST_NAME })).toBeVisible()
  })

  test('автор получает письмо, а одобренный план уже не изменить', async ({ page }) => {
    await lastLetter(product, { subject: 'Дизайн одобрен' })

    await signIn(page, product)
    await openWaiting(page)
    await expect(page.getByText('Дизайн одобрен', { exact: false }).first()).toBeVisible()
    await expect(page.getByLabel('Ожидаемый эффект')).toBeDisabled()

    // Сервер запрещает то же самое, а не только интерфейс.
    const cookies = await page.context().cookies()
    const csrf = cookies.find((cookie) => cookie.name === 'verdict_csrf')?.value ?? ''
    const testId = new URL(page.url()).pathname.split('/').at(-1)
    const refused = await page.request.patch(`/api/v1/tests/${testId}/plan`, {
      data: { answers: { expected_effect: 0.5 } },
      headers: { 'x-csrf-token': csrf },
    })
    expect(refused.status()).toBe(409)
  })
})
