import { expect, type Page, test } from '@playwright/test'

import { address, lastLetter, PASSWORD, pathFrom, RUN, verdict } from './helpers.ts'

/**
 * Критерий готовности этапа 4 (ТЗ 17.6): продакт заводит тест формой S7 →
 * переводит в дизайн → разговаривает с ассистентом, и тот пишет поле плана →
 * продакт вводит базовое значение и эффект → предрасчёт считает код →
 * карточка видна на канбане в колонке «Дизайн».
 *
 * Модель здесь записанная (`e2e/llm/design.json`), а цикл агента, инструменты,
 * очередь и поток SSE — настоящие: проверяется продукт, а не модель.
 *
 * Шаги идут по порядку и делят одну компанию, поэтому режим serial.
 */
test.describe('@stage4 дизайн теста с ассистентом', () => {
  test.describe.configure({ mode: 'serial' })

  const company = `E2E TEST ${RUN}`
  const owner = address('test-owner')
  const TEST_NAME = `Зелёная кнопка оплаты ${RUN}`

  async function signIn(page: Page, email: string) {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(email)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  test('владелец входит, заводит команду и метрику', async ({ page }) => {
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

    const letter = await lastLetter(owner)
    await page.goto(pathFrom(letter, '/invite'))
    await page.getByLabel('Имя').fill('Ольга Владелец')
    await page.getByLabel('Новый пароль').fill(PASSWORD)
    await page.getByLabel('Повторите пароль').fill(PASSWORD)
    await page.getByRole('button', { name: 'Создать аккаунт и войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()

    // Команда нужна форме теста, метрика — предрасчёту: без них дизайна нет.
    await page.goto('/settings/members')
    await page.getByRole('button', { name: '+ Команда' }).click()
    const team = page.getByRole('dialog')
    await team.getByLabel('Название').fill('Рост')
    await team.getByLabel('Описание').fill('Команда роста')
    await team.getByRole('button', { name: 'Сохранить' }).click()
    await expect(team).toBeHidden()

    await page.goto('/settings/metrics')
    await page.getByRole('main').getByRole('button', { name: 'Добавить метрику' }).click()
    const metric = page.getByRole('dialog')
    await metric.getByLabel('Название').fill('Конверсия в заказ')
    await metric.getByLabel('Единица').selectOption({ label: 'Пользователь' })
    await metric.getByLabel('Тип').selectOption({ label: 'Доля' })
    await metric.getByLabel('Хорошо — это').selectOption({ label: 'выше' })
    await metric.getByLabel('Определение').fill('Доля пользователей с заказом')
    await metric.getByRole('button', { name: 'Сохранить' }).click()
    await expect(metric).toBeHidden()
    await expect(page.getByRole('main').getByText('Конверсия в заказ')).toBeVisible()
  })

  test('идея уходит в бэклог и видна в своём разделе', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/backlog')

    await page.getByRole('button', { name: '+ Идея в бэклог' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Название').fill(`Идея ${RUN}`)
    await dialog.getByLabel('Что меняем').fill('Переписать онбординг')
    await dialog.getByRole('button', { name: 'Сохранить' }).click()

    // Идею сначала обсуждают: открывается её экран с чатом.
    await expect(page.getByRole('heading', { level: 1, name: `Идея ${RUN}` })).toBeVisible()
    await page.goto('/backlog')
    await expect(page.getByRole('button', { name: 'В работе · 1' })).toBeVisible()
    const backlog = page.getByRole('list', { name: 'Бэклог' })
    await expect(backlog.getByRole('link', { name: `Идея ${RUN}` })).toBeVisible()
  })

  test('форма заполняется и тест уходит в дизайн', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/tests/new/form')

    await page.getByLabel('Название').fill(TEST_NAME)
    await page.getByLabel('Команда').selectOption({ label: 'Рост' })
    await page.getByLabel('Что меняем').fill('Кнопка оплаты становится зелёной')
    await page.getByLabel('Гипотеза своими словами').fill('Зелёная заметнее — заказов больше')
    await page.getByLabel('Главная метрика').selectOption({ label: 'Конверсия в заказ' })
    await page.getByLabel('Платформа').selectOption({ label: 'iOS' })
    await page.getByRole('button', { name: 'Дальше: уточнения ассистента' }).click()

    await expect(page.getByRole('heading', { level: 1, name: TEST_NAME })).toBeVisible()
    await expect(page.getByText('Дизайн', { exact: false }).first()).toBeVisible()
    // Пока ответов нет, экран говорит, чего ассистенту не хватает.
    await expect(page.getByText('Ассистент ещё не получил ответы', { exact: false })).toBeVisible()
  })

  test('ассистент отвечает через воркера и пишет поле плана', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/tests')

    await page.getByRole('link', { name: TEST_NAME }).click()
    await expect(page.getByRole('heading', { level: 1, name: TEST_NAME })).toBeVisible()

    await page.getByLabel('Сообщение ассистенту').fill('Делим трафик по пользователям')
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()

    // Шаг делает воркер, ответ приходит потоком: ждём его, а не перезагрузки.
    await expect(page.getByText('делим по пользователям', { exact: false })).toBeVisible({
      timeout: 60_000,
    })

    // Поле плана записал ассистент — экран показывает его после обновления.
    await page.reload()
    await expect(page.getByLabel('Единица рандомизации')).toHaveValue('user')
    await expect(page.getByText('Версия 1', { exact: false })).toBeVisible()
  })

  test('предрасчёт считает код после базового значения и эффекта', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/tests')
    await page.getByRole('link', { name: TEST_NAME }).click()

    await expect(page.getByText('Предрасчёта нет', { exact: false })).toBeVisible()

    await page.getByLabel('Базовое значение').fill('0.12')
    await page.getByLabel('Ожидаемый эффект').fill('0.1')
    await page.getByLabel('Единиц в день').fill('5000')
    await page.getByLabel('Число вариантов').fill('2')
    await page.getByRole('button', { name: 'Сохранить и пересчитать' }).click()

    const estimate = page.getByLabel('Предрасчёт')
    await expect(estimate).toBeVisible({ timeout: 30_000 })
    await expect(estimate).toContainText('Выборка всего')
    await expect(estimate).toContainText('Срок, дней')
  })

  test('карточка теста стоит в колонке «Дизайн»', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/tests')

    const design = page.getByRole('region', { name: 'Дизайн', exact: true })
    await expect(design).toContainText('Дизайн · 1')
    await expect(design.getByRole('link', { name: TEST_NAME })).toBeVisible()
  })
})
