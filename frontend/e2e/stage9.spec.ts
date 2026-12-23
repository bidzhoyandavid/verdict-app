import { expect, type Page, test } from '@playwright/test'

import { closeOpened, lastLetter, RUN } from './helpers.ts'
import { Journey } from './journey.ts'

/**
 * Критерий готовности этапа 9 (ТЗ 17.11): у каждого статуса есть колонка и чей
 * ход; «Ждут меня» показывает ровно то, что требует действия; история тестов
 * находит решённый тест, а его карточка хранит всю жизнь теста; письма приходят
 * тем, кому действовать.
 *
 * Таблицы «статус → колонка → кто действует → письмо» целиком держат тесты
 * бэкенда (`tests/stage_9`); здесь — путь людей через экраны.
 */
test.describe('@stage9 канбан, история и письма', () => {
  test.afterEach(closeOpened)
  test.describe.configure({ mode: 'serial' })

  const journey = new Journey('board', RUN, 'Кнопка оплаты сверху')
  const { analyst, owner, product } = journey
  const NAME = journey.name
  const IDEA = `Отзывы на карточке ${RUN}`
  const REASON = 'Кнопка ломает вёрстку, эффекта не видно'

  async function waitingForMe(page: Page) {
    await page.goto('/tests')
    await page.getByLabel('Ждут меня').check()
  }

  test('владелец готовит компанию, витрину с назначениями и метрику', async ({ page }) => {
    await journey.prepareCompany(page)
  })

  test('аналитик подписывает SQL, продакт пишет план с назначениями', async ({ browser }) => {
    await journey.writePlan(browser)
  })

  test('под приложением нет пустой прокрутки, колонки доски стоят в ряд', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 600 })
    await journey.signIn(page, product)
    await page.goto('/tests')

    const columns = page.getByRole('main').getByRole('region')
    await expect(columns).toHaveCount(6)
    const tops = await columns.evaluateAll((items) =>
      items.map((item) => Math.round(item.getBoundingClientRect().top)),
    )
    expect(new Set(tops).size).toBe(1)

    // Экран дизайна длиннее окна: прокручивается он сам, а не страница под ним.
    await page.getByRole('link', { name: NAME }).click()
    await expect(page.getByRole('heading', { level: 1, name: NAME })).toBeVisible()
    await expect(page.getByLabel('Единица рандомизации')).toBeVisible()
    const extra = await page
      .locator('html')
      .evaluate((root) => root.scrollHeight - root.clientHeight)
    expect(extra).toBeLessThanOrEqual(0)
  })

  test('аналитик одобряет, продакт запускает и останавливает досрочно', async ({ browser }) => {
    await journey.launchAndStop(browser)
  })

  test('остановленный тест ждёт аналитика, а не продакта', async ({ browser }) => {
    const analystPage = await journey.asUser(browser, analyst)
    await waitingForMe(analystPage)
    const analysis = analystPage.getByRole('region', { name: 'Анализ' })
    await expect(analysis.getByRole('link', { name: NAME })).toBeVisible()
    await expect(analysis).toContainText('Сейчас у: вас')

    const page = await journey.asUser(browser, product)
    await waitingForMe(page)
    await expect(page.getByRole('link', { name: NAME })).toBeHidden()
    // Без фильтра продакт свой тест видит.
    await page.getByLabel('Ждут меня').uncheck()
    await expect(page.getByRole('link', { name: NAME })).toBeVisible()
  })

  test('идею обсуждают в бэклоге, отклоняют с причиной, возвращают и делают тестом', async ({
    page,
  }) => {
    await journey.signIn(page, product)
    await page.goto('/tests')
    await page.getByRole('link', { name: 'Бэклог' }).click()
    await page.getByRole('button', { name: '+ Идея в бэклог' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Название').fill(IDEA)
    await dialog.getByRole('button', { name: 'Сохранить' }).click()
    await expect(page.getByRole('heading', { level: 1, name: IDEA })).toBeVisible()

    await page.getByLabel('Сообщение ассистенту').fill('Стоит ли это проверять?')
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()
    await expect(page.getByText('Идею стоит проверить', { exact: false })).toBeVisible({
      timeout: 60_000,
    })
    // Что понял ассистент, видно рядом без перезагрузки.
    await expect(page.getByLabel('О чём тест')).toContainText('Короткий онбординг')

    await page.getByRole('button', { name: 'Отклонить' }).click()
    await page.getByRole('dialog').getByLabel('Причина').fill('Мало новых пользователей')
    await page.getByRole('dialog').getByRole('button', { name: 'Отклонить' }).click()
    await expect(page.getByText('Мало новых пользователей')).toBeVisible()

    await page.goto('/backlog')
    await page.getByRole('button', { name: 'Отклонённые · 1' }).click()
    await page.getByRole('link', { name: IDEA }).click()
    await page.getByRole('button', { name: 'Вернуть в бэклог' }).click()
    await page.getByRole('button', { name: 'Сделать тестом' }).click()

    // Номер появляется, когда идея стала тестом.
    await expect(page.getByText('RS-002')).toBeVisible()
    await page.goto('/tests')
    const design = page.getByRole('region', { name: 'Дизайн', exact: true })
    await expect(design.getByRole('link', { name: IDEA })).toBeVisible()
    await expect(design.getByText('RS-002')).toBeVisible()
  })

  test('новый тест начинается с рассказа, план заполняет ассистент', async ({ page }) => {
    await journey.signIn(page, product)
    await page.goto('/tests')
    await page.getByRole('link', { name: '+ Новый тест' }).click()
    await expect(page.getByLabel('Команда')).not.toHaveValue('')
    await page.getByLabel('Что хотите проверить?').fill('Хотим показать доставку в карточке')
    await page.getByRole('button', { name: 'Обсудить с ассистентом' }).click()

    await expect(
      page.getByRole('heading', { level: 1, name: 'Хотим показать доставку в карточке' }),
    ).toBeVisible()
    await expect(page.getByText('делим по пользователям', { exact: false })).toBeVisible({
      timeout: 60_000,
    })
    await expect(page.getByLabel('Единица рандомизации')).toHaveValue('user')
  })

  test('вывод проверяет аналитик из «Ждут меня», продакт решает', async ({ browser }) => {
    const page = await journey.asUser(browser, product)
    await journey.openTest(page)
    await page.getByRole('button', { name: 'Начать анализ' }).click()
    await page.getByRole('button', { name: 'Запустить', exact: true }).click()
    await Journey.continueWithCaveat(page)
    await expect(page.getByText('Вывод на проверке')).toBeVisible()

    const analystPage = await journey.asUser(browser, analyst)
    await waitingForMe(analystPage)
    await analystPage.getByRole('link', { name: NAME }).click()
    await analystPage.getByRole('button', { name: 'Одобрить вывод' }).click()
    const approve = analystPage.getByRole('dialog')
    const early = approve.getByLabel(/Тест остановлен досрочно/)
    if (await early.isVisible()) await early.check()
    await approve.getByRole('button', { name: 'Одобрить вывод' }).click()
    await expect(approve).toBeHidden()
    // Вывод одобрен — ход за продактом, у аналитика ждать нечего.
    await waitingForMe(analystPage)
    await expect(analystPage.getByRole('link', { name: NAME })).toBeHidden()

    await page.reload()
    await page.getByRole('radio', { name: 'Не выкатывать' }).check()
    await page.getByLabel('Обоснование').fill(REASON)
    await page.getByRole('button', { name: 'Зафиксировать решение' }).click()
    await expect(
      page.getByRole('list', { name: 'Решения' }).getByText('Не выкатывать — Пётр Продакт'),
    ).toBeVisible({ timeout: 30_000 })
  })

  test('история находит тест, сводит по метрике и ведёт в полную историю', async ({ page }) => {
    await journey.signIn(page, product)
    await page.getByRole('link', { name: 'История' }).click()
    await page.getByLabel('Поиск').fill(RUN)
    const table = page.getByRole('table', { name: 'Завершённые тесты' })
    const row = table.getByRole('row', { name: new RegExp(NAME) })
    await expect(row).toContainText('Не выкатывать')
    await expect(row).toContainText(REASON)
    await expect(row).toContainText('Конверсия в оплату')

    await page.getByLabel('Метрика').selectOption({ label: 'Конверсия в оплату' })
    await expect(page.getByText('Тестов: 1 · выкатили: 0')).toBeVisible()
    await page.getByLabel('Решение').selectOption({ label: 'Выкатить на 100 %' })
    await expect(page.getByText('Завершённых тестов не нашлось.')).toBeVisible()
    await page.getByLabel('Решение').selectOption({ label: 'Не выкатывать' })

    await row.getByRole('link', { name: NAME }).click()
    const history = page.getByRole('list', { name: 'Полная история' })
    await expect(history).toContainText('Версия плана')
    await expect(history).toContainText('Анна Аналитик: дизайн одобрен')
    await expect(history).toContainText('Анализ по плану — Пётр Продакт')
    await expect(history).toContainText('Анна Аналитик: вывод одобрен')
    await expect(history).toContainText('Не выкатывать — Пётр Продакт')
    await history
      .getByText(/\d+ запрос/)
      .first()
      .click()
    await expect(history.getByText('FROM shop.orders').first()).toBeVisible()
  })

  test('новая версия SQL метрики — письмо аналитику, ссылка открывает метрику', async ({
    browser,
  }) => {
    const ownerPage = await journey.asUser(browser, owner)
    await ownerPage.goto('/settings/metrics')
    await ownerPage.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = ownerPage.getByRole('dialog')
    await card.getByLabel('Эталонный SQL').fill(`${Journey.METRIC_SQL}\n-- v2`)
    await card.getByRole('button', { name: 'Сохранить версию SQL' }).click()
    await expect(card.getByText('Версия 2')).toBeVisible()

    const letter = await lastLetter(analyst, { subject: 'Метрике нужна проверка' })
    expect(letter.text).toContain('Конверсия в оплату')
    const link = letter.text.match(/https?:\/\/\S*(\/settings\/metrics\?metric=[0-9a-f-]{36})/)
    expect(link).not.toBeNull()
    const page = await journey.asUser(browser, analyst)
    await page.goto(link![1]!)
    const opened = page.getByRole('dialog')
    await expect(opened.getByText('Версия 2')).toBeVisible()
    await expect(opened.getByText('Нужна проверка').first()).toBeVisible()
  })
})
