import { expect, test } from '@playwright/test'

import { closeOpened, lastLetter, RUN } from './helpers.ts'
import { Journey } from './journey.ts'

/**
 * Критерий готовности этапа 7 (ТЗ 17.9): остановленный тест анализируют строго
 * по плану; инструкция продакта становится отклонением и не выполняется без
 * подтверждения аналитика, подписавшего план (15.5); конвейер спрашивает
 * только о расхождении данных с планом; готовый анализ уходит на проверку
 * вывода.
 *
 * Модель записанная (`e2e/llm/analysis.json`): она переводит слова в
 * отклонение, а запись, проверку и запрет запуска делает код.
 */
test.describe('@stage7 анализ по плану', () => {
  test.afterEach(closeOpened)
  test.describe.configure({ mode: 'serial' })

  const journey = new Journey('analysis', RUN, 'Новая кнопка оплаты')
  const { analyst, product } = journey
  const NAME = journey.name

  test('владелец готовит компанию, витрину с назначениями и метрику', async ({ page }) => {
    await journey.prepareCompany(page)
  })

  test('аналитик подписывает SQL, продакт пишет план с назначениями', async ({ browser }) => {
    await journey.writePlan(browser)
  })

  test('аналитик одобряет, продакт запускает и останавливает досрочно', async ({ browser }) => {
    await journey.launchAndStop(browser)
  })

  test('продакт просит словами — отклонение ждёт подписавшего план', async ({ page }) => {
    await journey.signIn(page, product)
    await journey.openTest(page)
    await page.getByRole('button', { name: 'Начать анализ' }).click()

    const deviations = page.getByRole('region', { name: 'Отклонения от плана' })
    await expect(deviations).toContainText('Отклонений нет')
    await expect(page.getByRole('region', { name: 'Запросы' })).toContainText('Конверсия в оплату')

    await page.getByLabel('Сообщение ассистенту').fill('Обрежь выбросы сверху')
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()
    await expect(deviations).toContainText('Обрезать выбросы выше 99-го перцентиля', {
      timeout: 30_000,
    })
    await expect(deviations).toContainText('«Обрежь выбросы сверху»')
    await expect(deviations).toContainText('Выборка та же; крайние значения ограничены.')

    await page.getByRole('button', { name: 'Отправить на подтверждение' }).click()
    await expect(
      page.getByText('Отклонения ждут аналитика, подписавшего план. Ему ушло письмо.'),
    ).toBeVisible()
    await expect(page.getByRole('button', { name: 'Подтвердить и запустить' })).toBeHidden()

    // Сервер запрещает то же самое: продакт не подтверждает своё отклонение.
    const testId = new URL(page.url()).pathname.split('/').at(-1)
    const runs = (await (await page.request.get(`/api/v1/tests/${testId}/analysis`)).json()) as {
      id: string
    }[]
    const refused = await page.request.post(
      `/api/v1/tests/${testId}/analysis/${runs[0]?.id}/confirm`,
      { headers: { 'x-csrf-token': await Journey.csrf(page) } },
    )
    expect(refused.status()).toBe(403)
  })

  test('аналитик подтверждает, расчёт задаёт вопрос, тест уходит на проверку вывода', async ({
    browser,
  }) => {
    const letter = await lastLetter(analyst, { subject: 'Анализ ждёт подтверждения' })
    expect(letter.text).toContain(NAME)

    const analystPage = await journey.asUser(browser, analyst)
    // Ссылка в письме ведёт прямо на тест, без токена: вход — обычный.
    await analystPage.goto(Journey.testLink(letter.text))
    await expect(analystPage.getByRole('heading', { level: 1, name: NAME })).toBeVisible()
    await expect(
      analystPage.getByText('Вы подписали план: проверьте отклонения и подтвердите запуск.'),
    ).toBeVisible()
    await analystPage.getByRole('button', { name: 'Подтвердить и запустить' }).click()

    // Тест остановлен в день запуска: выборка не добрана — вопрос, а не молчаливый вывод.
    const question = analystPage.getByRole('region', { name: 'Вопрос по данным' })
    await expect(question).toBeVisible({ timeout: 90_000 })
    const steps = analystPage.getByRole('list', { name: 'Ход анализа' })
    await expect(steps.getByText('готово')).toHaveCount(5)
    await expect(question.getByRole('group', { name: 'Выборка меньше плановой' })).toBeVisible()

    const page = await journey.asUser(browser, product)
    await journey.openTest(page)
    await Journey.continueWithCaveat(page)

    // Готовый анализ уходит на проверку вывода, и экран теста — уже отчёт (S12, этап 8).
    const outcome = page.getByLabel('Вердикт')
    await expect(outcome).toBeVisible({ timeout: 30_000 })
    await expect(outcome).toContainText('Остановлен досрочно')
    await expect(outcome).toContainText('Выборка меньше плановой')
    await expect(page.getByText('Вывод на проверке')).toBeVisible()

    const review = await lastLetter(analyst, { subject: 'Нужна проверка вывода' })
    expect(review.text).toContain(NAME)
  })
})
