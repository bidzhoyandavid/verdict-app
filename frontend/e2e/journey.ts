import { type Browser, expect, type Page } from '@playwright/test'

import { address, lastLetter, openPage, PASSWORD, pathFrom, verdict, WAREHOUSE } from './helpers.ts'

/**
 * Золотой сценарий до остановки теста: общий у этапов 7 и 8. Каждый этап
 * проходит его в своей компании (`prefix`), чтобы наборы не делили людей и
 * письма и шли в любом порядке.
 */
export class Journey {
  readonly company: string
  readonly owner: string
  readonly analyst: string
  readonly product: string
  readonly name: string

  constructor(prefix: string, run: string, testName: string) {
    this.company = `E2E ${prefix.toUpperCase()} ${run}`
    this.owner = address(`${prefix}-owner`)
    this.analyst = address(`${prefix}-analyst`)
    this.product = address(`${prefix}-product`)
    this.name = `${testName} ${run}`
  }

  // Строка на пользователя: оплаченный заказ за период теста — 1, иначе 0.
  static readonly METRIC_SQL = [
    'SELECT user_id AS unit_id,',
    "       max(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS value",
    'FROM shop.orders',
    'WHERE created_at >= {start} AND created_at < {end}',
    'GROUP BY user_id',
  ].join('\n')

  async signIn(page: Page, email: string) {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(email)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  async acceptInvite(page: Page, email: string, name: string) {
    const letter = await lastLetter(email, { subject: 'Приглашение' })
    await page.goto(pathFrom(letter, '/invite'))
    await page.getByLabel('Имя').fill(name)
    await page.getByLabel('Новый пароль').fill(PASSWORD)
    await page.getByLabel('Повторите пароль').fill(PASSWORD)
    await page.getByRole('button', { name: 'Создать аккаунт и войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  async openTest(page: Page) {
    await page.goto('/tests')
    await page.getByRole('link', { name: this.name }).click()
    await expect(page.getByRole('heading', { level: 1, name: this.name })).toBeVisible()
  }

  async asUser(browser: Browser, email: string): Promise<Page> {
    const page = await openPage(browser)
    await this.signIn(page, email)
    return page
  }

  /** Ссылка из письма — путь к тесту: вход обычный, токена в ней нет. */
  static testLink(text: string): string {
    const link = text.match(/https?:\/\/\S*(\/tests\/[0-9a-f-]{36})/)
    expect(link).not.toBeNull()
    return link![1]!
  }

  static async csrf(page: Page): Promise<string> {
    const cookies = await page.context().cookies()
    return cookies.find((cookie) => cookie.name === 'verdict_csrf')?.value ?? ''
  }

  /** Владелец: компания, витрина с назначениями, команда, люди, метрика с SQL. */
  async prepareCompany(page: Page) {
    await verdict(
      'company',
      'create',
      '--name',
      this.company,
      '--owner-email',
      this.owner,
      '--owner-name',
      'Владелец',
    )
    await this.acceptInvite(page, this.owner, 'Ольга Владелец')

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
    for (const table of ['shop.orders', 'shop.experiment_assignment']) {
      await tables.getByRole('checkbox', { name: table }).check()
    }
    await tables.getByRole('button', { name: 'Сохранить' }).click()
    await expect(tables).toBeHidden()

    await page.goto('/settings/members')
    await page.getByRole('button', { name: '+ Команда' }).click()
    const team = page.getByRole('dialog')
    await team.getByLabel('Название').fill('Рост')
    await team.getByRole('button', { name: 'Сохранить' }).click()
    await expect(team).toBeHidden()

    for (const [email, role] of [
      [this.analyst, 'Аналитик'],
      [this.product, 'Продакт'],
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
    await approvers.getByRole('checkbox', { name: this.analyst }).check()
    await approvers.getByRole('button', { name: 'Сохранить' }).click()
    await expect(approvers).toBeHidden()

    await page.goto('/settings/metrics')
    const main = page.getByRole('main')
    await main.getByRole('button', { name: 'Добавить метрику' }).click()
    const metric = page.getByRole('dialog')
    await metric.getByLabel('Название').fill('Конверсия в оплату')
    await metric.getByLabel('Единица').selectOption({ label: 'Пользователь' })
    await metric.getByLabel('Тип').selectOption({ label: 'Доля' })
    await metric.getByLabel('Хорошо — это').selectOption({ label: 'выше' })
    await metric.getByLabel('Определение').fill('Доля пользователей с оплаченным заказом')
    await metric.getByRole('button', { name: 'Сохранить' }).click()
    await expect(metric).toBeHidden()
    await main.getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')
    await card.getByLabel('Эталонный SQL').fill(Journey.METRIC_SQL)
    await card.getByRole('button', { name: 'Сохранить версию SQL' }).click()
    await expect(card.getByText('Версия 1')).toBeVisible()
  }

  /** Аналитик подписывает SQL метрики, продакт пишет план с назначениями и отправляет. */
  async writePlan(browser: Browser) {
    const analystPage = await openPage(browser)
    await this.acceptInvite(analystPage, this.analyst, 'Анна Аналитик')
    await analystPage.goto('/settings/metrics')
    await analystPage.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = analystPage.getByRole('dialog')
    await card.getByRole('button', { name: 'Проверить на данных' }).click()
    await card.getByRole('button', { name: 'Оценить и выполнить' }).click()
    await card.getByRole('button', { name: 'Отметить SQL проверенным' }).click({ timeout: 60_000 })
    await expect(card.getByText('Версия отмечена проверенной.')).toBeVisible()

    const page = await openPage(browser)
    await this.acceptInvite(page, this.product, 'Пётр Продакт')
    await page.goto('/tests/new/form')
    await page.getByLabel('Название').fill(this.name)
    await page.getByLabel('Команда').selectOption({ label: 'Рост' })
    await page.getByLabel('Что меняем').fill('Кнопка оплаты крупнее')
    await page.getByLabel('Гипотеза своими словами').fill('Крупная кнопка — больше оплат')
    await page.getByLabel('Главная метрика').selectOption({ label: 'Конверсия в оплату' })
    await page.getByRole('button', { name: 'Дальше: уточнения ассистента' }).click()
    await expect(page.getByRole('heading', { level: 1, name: this.name })).toBeVisible()

    await page.getByLabel('Единица рандомизации').selectOption({ label: 'Пользователь' })
    await page.getByLabel('Ожидаемый эффект').fill('0.1')
    await page.getByLabel('Число вариантов').fill('2')
    await page.getByLabel('Базовое значение').fill('0.5')
    await page.getByLabel('Единиц в день').fill('5000')
    await page.getByLabel('Ограничители').fill('Отмены заказов')
    await page.getByLabel('Исключения').fill('Сотрудники')
    // Без назначений анализ не узнает, кто в какой группе.
    const fields = {
      'Таблица назначений': 'shop.experiment_assignment',
      'Колонка единицы': 'user_id',
      'Колонка варианта': 'variant',
      'Контрольная группа': 'control',
      'Колонка теста': 'experiment',
      'Ключ теста': 'checkout-2026',
    }
    for (const [label, value] of Object.entries(fields)) {
      await page.getByLabel(label, { exact: true }).fill(value)
    }
    await page.getByRole('button', { name: 'Сохранить и пересчитать' }).click()
    await expect(page.getByLabel('Предрасчёт')).toContainText('Выборка всего')

    const check = page.getByRole('region', { name: 'Проверить назначения' })
    await check.getByRole('button', { name: 'Проверить назначения' }).click()
    const groups = check.getByRole('table', { name: 'Единицы по вариантам' })
    await expect(groups).toBeVisible({ timeout: 60_000 })
    await expect(check.getByText('Назначения в порядке.')).toBeVisible()
    await expect(check.getByText('Всего единиц: 2 000')).toBeVisible()

    await page.getByRole('button', { name: 'Отправить аналитику' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Отправить на проверку' }).click()
    await expect(page).toHaveURL(/\/tests$/)
  }

  /** Аналитик одобряет дизайн; продакт пишет задачу, запускает и останавливает досрочно. */
  async launchAndStop(browser: Browser) {
    const analystPage = await this.asUser(browser, this.analyst)
    await analystPage.goto('/tests')
    await analystPage.getByLabel('Ждут меня').check()
    await analystPage.getByRole('link', { name: this.name }).click()
    await analystPage.getByRole('button', { name: 'Взять в работу' }).click()
    await expect(analystPage.getByText('Проверку ведёте вы.')).toBeVisible()
    await analystPage.getByRole('button', { name: 'Одобрить дизайн' }).click()
    await analystPage.getByRole('dialog').getByRole('button', { name: 'Одобрить дизайн' }).click()
    await expect(analystPage).toHaveURL(/\/tests$/)

    const page = await this.asUser(browser, this.product)
    await this.openTest(page)
    await page.getByLabel('Ключ флага').fill('big-pay-button')
    await page.getByLabel('Что сделать').fill('Крупная кнопка оплаты варианту B')
    await page.getByLabel('Логирование').fill('exposure: user_id, variant, ts')
    await page.getByLabel('Критерии готовности').fill('Флаг выключается без релиза')
    await page.getByRole('button', { name: 'Сохранить задачу' }).click()
    await page.getByRole('button', { name: 'Отметить запуск' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Тест запущен' }).click()
    await expect(page.getByText(/^День 1 из \d+$/)).toBeVisible()

    await page.getByRole('button', { name: 'Остановить досрочно' }).click()
    const stop = page.getByRole('dialog')
    await stop.getByLabel('Сбой или вред').check()
    await stop.getByLabel('Подробности').fill('Кнопка перекрывает цену на узких экранах')
    await stop.getByRole('button', { name: 'Остановить тест' }).click()
    await expect(stop).toBeHidden()
    // Остановленный тест ждёт анализа: начинают на S10, где видна причина.
    await expect(page.getByText('Кнопка перекрывает цену на узких экранах')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Начать анализ' })).toBeVisible()
    return page
  }

  /**
   * Ответить «продолжить с оговоркой» на вопросы конвейера: тест остановлен в
   * день запуска, выборка не добрана. После ответа экран теста — отчёт.
   */
  static async continueWithCaveat(page: Page) {
    const ask = page.getByRole('region', { name: 'Вопрос по данным' })
    await expect(ask).toBeVisible({ timeout: 90_000 })
    for (const group of await ask.getByRole('group').all()) {
      await group.getByLabel('Продолжить с оговоркой').check()
    }
    await ask.getByRole('button', { name: 'Ответить' }).click()
    await expect(page.getByLabel('Вердикт')).toBeVisible({ timeout: 30_000 })
  }
}
