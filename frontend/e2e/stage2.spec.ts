import { expect, type Page, test } from '@playwright/test'

import { address, lastLetter, PASSWORD, pathFrom, RUN, verdict, WAREHOUSE } from './helpers.ts'

/**
 * Критерий готовности этапа 2 (ТЗ 17.4): владелец подключает хранилище только
 * на чтение → тест проходит через воркера → выбирает видимые таблицы и
 * исключает колонку с персональными данными → задаёт лимиты компании →
 * отзывает доступ.
 *
 * Запрет на запись и подтверждение дорогого запроса проверяются на уровне
 * бэкенда: до этапа 3 в интерфейсе нет места, где человек пишет SQL.
 *
 * Шаги идут по порядку и делят одну компанию, поэтому режим serial.
 */
test.describe('@stage2 владелец подключает хранилище', () => {
  test.describe.configure({ mode: 'serial' })

  const company = `E2E WH ${RUN}`
  const owner = address('wh-owner')

  async function openConnections(page: Page) {
    await page.getByRole('link', { name: 'Хранилище данных' }).click()
    await expect(page.getByRole('heading', { name: 'Хранилище данных', level: 1 })).toBeVisible()
    return page.getByRole('main')
  }

  test('владелец входит по письму и видит пустой список подключений', async ({ page }) => {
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

    const main = await openConnections(page)
    await expect(main.getByText('Подключений пока нет', { exact: false })).toBeVisible()
  })

  test('тест подключения проходит через воркера, после него подключение сохраняется', async ({
    page,
  }) => {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(owner)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    const main = await openConnections(page)

    await main.getByRole('button', { name: 'Добавить подключение' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Название').fill('Витрина заказов')
    await dialog.getByLabel('Хост').fill(WAREHOUSE.host)
    await dialog.getByLabel('Порт').fill(WAREHOUSE.port)
    await dialog.getByLabel('База').fill(WAREHOUSE.database)
    await dialog.getByLabel('Пользователь').fill(WAREHOUSE.username)
    await dialog.getByLabel('Пароль', { exact: true }).fill(WAREHOUSE.secret)

    // Сохранить нельзя, пока тест не пройден (правило 15.2).
    await expect(dialog.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
    await dialog.getByRole('button', { name: 'Тест подключения' }).click()

    // Тест выполняет воркер: ждём его ответа, а не мгновенного результата.
    await expect(dialog.getByText('Права только на чтение')).toBeVisible({ timeout: 30_000 })
    // Предупреждение о персональных данных — по таблице, с перечнем колонок.
    await expect(dialog.getByText('shop.users: похоже на персональные данные')).toBeVisible()

    await dialog.getByRole('button', { name: 'Сохранить' }).click()
    await expect(dialog).toBeHidden()
    await expect(main.getByText('Витрина заказов')).toBeVisible()
    await expect(main.getByText('таблицы не выбраны')).toBeVisible()
  })

  test('владелец выбирает видимые таблицы и исключает колонку с почтой', async ({ page }) => {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(owner)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    const main = await openConnections(page)

    await main.getByRole('button', { name: 'Видимые таблицы' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByRole('checkbox', { name: 'shop.orders' }).check()
    await dialog.getByRole('checkbox', { name: 'shop.users' }).check()
    await dialog.getByLabel('Исключить колонки').last().fill('email, phone')
    await dialog.getByRole('button', { name: 'Сохранить' }).click()
    await expect(dialog).toBeHidden()

    await expect(main.getByText('Таблиц: 2')).toBeVisible()

    // Исключение сохранилось: при повторном открытии колонка всё ещё в поле.
    await main.getByRole('button', { name: 'Видимые таблицы' }).click()
    await expect(page.getByRole('dialog').getByLabel('Исключить колонки').last()).toHaveValue(
      'email, phone',
    )
  })

  test('владелец задаёт лимиты компании', async ({ page }) => {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(owner)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    const main = await openConnections(page)

    await main.getByLabel('Таймаут запроса, секунд').fill('45')
    await main.getByLabel('Максимум прочитанных строк').fill('1000000')
    await main.getByRole('button', { name: 'Сохранить лимиты' }).click()
    await expect(main.getByText('Лимиты сохранены')).toBeVisible()

    await page.reload()
    await expect(page.getByLabel('Таймаут запроса, секунд')).toHaveValue('45')
  })

  test('отзыв доступа убирает кнопки подключения', async ({ page }) => {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(owner)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    const main = await openConnections(page)

    await main.getByRole('button', { name: 'Отозвать доступ' }).click()
    await expect(main.getByText('Доступ отозван')).toBeVisible()
    await expect(main.getByRole('button', { name: 'Видимые таблицы' })).toBeHidden()
  })
})
