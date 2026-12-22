import { expect, type Page, test } from '@playwright/test'

import { closeOpened, lastLetter, RUN } from './helpers.ts'
import { Journey } from './journey.ts'

/**
 * Критерий готовности этапа 8 (ТЗ 17.10): золотой сценарий проходит целиком —
 * от входа владельца до решения продакта. Контрольный набор: отчёт с вердиктом
 * простыми словами и подробно; решение недоступно до одобрения вывода; возврат
 * вывода с вопросом запускает повторный анализ; одобрение — по тому же
 * аналитику; после решения — карточка завершённого теста (S17).
 *
 * Чат по отчёту здесь не трогаем: его границы держат записанные диалоги
 * (`tests/golden/report`), а сквозной прогон — про путь людей и письма.
 */
test.describe('@stage8 отчёт, вывод и решение', () => {
  test.afterEach(closeOpened)
  test.describe.configure({ mode: 'serial' })

  const journey = new Journey('decision', RUN, 'Крупная кнопка оплаты')
  const { analyst, product } = journey
  const NAME = journey.name
  const QUESTION = 'Почему выборка меньше плановой? Проверьте, все ли назначения учтены.'

  /** Анализ по плану без отклонений: запуск сразу, вопрос конвейера — с оговоркой. */
  async function analyse(page: Page) {
    await page.getByRole('button', { name: 'Начать анализ' }).click()
    await expect(page.getByRole('region', { name: 'Отклонения от плана' })).toContainText(
      'Отклонений нет',
    )
    await page.getByRole('button', { name: 'Запустить', exact: true }).click()
    await Journey.continueWithCaveat(page)
    await expect(page.getByText('Вывод на проверке')).toBeVisible()
  }

  test('владелец готовит компанию, витрину с назначениями и метрику', async ({ page }) => {
    await journey.prepareCompany(page)
  })

  test('аналитик подписывает SQL, продакт пишет план с назначениями', async ({ browser }) => {
    await journey.writePlan(browser)
  })

  test('аналитик одобряет, продакт запускает и останавливает досрочно', async ({ browser }) => {
    await journey.launchAndStop(browser)
  })

  test('продакт анализирует: отчёт простыми словами, решать пока нельзя', async ({ page }) => {
    await journey.signIn(page, product)
    await journey.openTest(page)
    await analyse(page)

    // Продакту — «Для команды»: вердикт словами и главные цифры.
    await expect(page.getByRole('button', { name: 'Для команды' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await expect(page.getByRole('heading', { name: 'Главные цифры' })).toBeVisible()
    await page.getByRole('button', { name: 'Подробно' }).click()
    await expect(page.getByRole('tab', { name: 'Проверки' })).toBeVisible()
    await page.getByRole('tab', { name: 'Запросы' }).click()
    await expect(page.getByText('FROM shop.orders').first()).toBeVisible()

    // Решать и подписывать вывод продакту нечего: ни кнопок, ни права на сервере.
    await expect(page.getByRole('button', { name: 'Одобрить вывод' })).toBeHidden()
    await expect(page.getByRole('button', { name: 'Зафиксировать решение' })).toBeHidden()
    const testId = new URL(page.url()).pathname.split('/').at(-1)
    const report = (await (await page.request.get(`/api/v1/tests/${testId}/report`)).json()) as {
      run_id: string
    }
    const early = await page.request.post(`/api/v1/tests/${testId}/decision`, {
      data: { run_id: report.run_id, kind: 'no_ship', reason: 'Рано' },
      headers: { 'x-csrf-token': await Journey.csrf(page) },
    })
    expect(early.status()).toBe(409)
  })

  test('аналитик возвращает вывод с вопросом — продакт анализирует заново', async ({ browser }) => {
    const review = await lastLetter(analyst, { subject: 'Нужна проверка вывода' })
    expect(review.text).toContain(NAME)
    const analystPage = await journey.asUser(browser, analyst)
    await analystPage.goto(Journey.testLink(review.text))
    // Аналитику отчёт открывается подробно.
    await expect(analystPage.getByRole('button', { name: 'Подробно' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await analystPage.getByRole('button', { name: 'Вернуть с вопросом' }).click()
    const dialog = analystPage.getByRole('dialog')
    await dialog.getByLabel('Вопрос к анализу').fill(QUESTION)
    await dialog.getByRole('button', { name: 'Вернуть', exact: true }).click()
    await expect(dialog).toBeHidden()

    const returned = await lastLetter(product, { subject: 'Вывод возвращён с вопросом' })
    expect(returned.text).toContain(QUESTION)
    const page = await journey.asUser(browser, product)
    await page.goto(Journey.testLink(returned.text))
    await expect(page.getByText(QUESTION, { exact: true })).toBeVisible()
    await analyse(page)
  })

  test('аналитик одобряет вывод — продакт решает, тест становится карточкой', async ({
    browser,
  }) => {
    const analystPage = await journey.asUser(browser, analyst)
    await journey.openTest(analystPage)
    const panel = analystPage.getByRole('heading', { name: 'Проверка вывода' }).locator('..')
    await expect(panel).toContainText(`Вывод возвращён с вопросом — Анна Аналитик`)
    await analystPage.getByRole('button', { name: 'Одобрить вывод' }).click()
    const dialog = analystPage.getByRole('dialog')
    // «Выкатывать» после досрочной остановки подписывают отдельным подтверждением.
    const early = dialog.getByLabel(/Тест остановлен досрочно/)
    if (await early.isVisible()) await early.check()
    await dialog.getByRole('button', { name: 'Одобрить вывод' }).click()
    await expect(dialog).toBeHidden()

    const approved = await lastLetter(product, { subject: 'Вывод одобрен' })
    const page = await journey.asUser(browser, product)
    await page.goto(Journey.testLink(approved.text))
    await page.getByRole('radio', { name: 'Не выкатывать' }).check()
    await page.getByLabel('Обоснование').fill('Кнопка ломает вёрстку, эффекта не видно')
    await page.getByRole('button', { name: 'Зафиксировать решение' }).click()

    // S17: итог сверху, ход теста и история подписей — только для чтения.
    await expect(
      page.getByRole('list', { name: 'Решения' }).getByText('Не выкатывать — Пётр Продакт'),
    ).toBeVisible({ timeout: 30_000 })
    // Обоснование — в панели решения; та же строка есть и в полной истории (этап 9).
    await expect(
      page
        .getByRole('list', { name: 'Решения' })
        .getByText('Кнопка ломает вёрстку, эффекта не видно'),
    ).toBeVisible()
    await expect(page.getByRole('button', { name: 'Зафиксировать решение' })).toBeHidden()
    const record = page.getByRole('region', { name: 'Ход теста' })
    await expect(record).toContainText('Кнопка перекрывает цену на узких экранах')
    await expect(record).toContainText('Крупная кнопка оплаты варианту B')
    const history = page.getByRole('list', { name: 'История плана' })
    await expect(history).toContainText('Анна Аналитик: дизайн одобрен')
    await expect(history).toContainText(`Анна Аналитик: вывод возвращён: ${QUESTION}`)
    await expect(history).toContainText('Анна Аналитик: вывод одобрен')

    const decided = await lastLetter(analyst, { subject: 'Решение по тесту принято' })
    expect(decided.text).toContain(NAME)
  })
})
