import { expect, type Page, test } from '@playwright/test'

import { address, lastLetter, PASSWORD, pathFrom, RUN, verdict, WAREHOUSE } from './helpers.ts'

/**
 * Критерий готовности этапа 3 (ТЗ 17.5): владелец заводит метрику с эталонным
 * SQL → проверяет её на данных живой витрины → аналитик отмечает SQL
 * проверенным → владелец добавляет пример запроса, вторая версия показывает
 * разницу, и её тоже проверяют на данных.
 *
 * Проверка идёт через воркера и настоящую демо-витрину: оценка, лимит
 * компании и журнал — те же, что у любого запроса этапа 2 (правило 15.1).
 *
 * Шаги идут по порядку и делят одну компанию, поэтому режим serial.
 */
test.describe('@stage3 каталог метрик и библиотека запросов', () => {
  test.describe.configure({ mode: 'serial' })

  const company = `E2E CAT ${RUN}`
  const owner = address('cat-owner')
  const analyst = address('cat-analyst')

  // Доля пользователей с заказом за период. Договор колонок — из раздела 14:
  // `units` — число единиц наблюдения, `value` — значение метрики.
  const METRIC_SQL = [
    'SELECT count(DISTINCT u.id) AS units,',
    '       count(DISTINCT o.user_id)::float8 / nullif(count(DISTINCT u.id), 0) AS value',
    'FROM shop.users AS u',
    'LEFT JOIN shop.orders AS o',
    '  ON o.user_id = u.id AND o.created_at >= {start} AND o.created_at < {end}',
    'WHERE u.created_at >= {start} AND u.created_at < {end}',
  ].join('\n')

  const EXAMPLE_SQL = 'SELECT status, count(*) AS orders FROM shop.orders GROUP BY status'
  const EXAMPLE_SQL_V2 = [
    'SELECT status, count(*) AS orders',
    'FROM shop.orders',
    'WHERE created_at >= {start} AND created_at < {end}',
    'GROUP BY status',
  ].join('\n')

  async function signIn(page: Page, email: string) {
    await page.goto('/login')
    await page.getByLabel('Почта').fill(email)
    await page.getByLabel('Пароль', { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: 'Войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  async function acceptInvite(page: Page, email: string, name: string) {
    const letter = await lastLetter(email)
    await page.goto(pathFrom(letter, '/invite'))
    await page.getByLabel('Имя').fill(name)
    await page.getByLabel('Новый пароль').fill(PASSWORD)
    await page.getByLabel('Повторите пароль').fill(PASSWORD)
    await page.getByRole('button', { name: 'Создать аккаунт и войти' }).click()
    await expect(page.getByRole('navigation', { name: 'Основное меню' })).toBeVisible()
  }

  test('владелец входит, подключает витрину и зовёт аналитика', async ({ page }) => {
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

    // Подключение нужно всему этапу: без него проверять SQL негде.
    await page.goto('/settings/connections')
    await page.getByRole('main').getByRole('button', { name: 'Добавить подключение' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Название').fill('Витрина заказов')
    await dialog.getByLabel('Хост').fill(WAREHOUSE.host)
    await dialog.getByLabel('Порт').fill(WAREHOUSE.port)
    await dialog.getByLabel('База').fill(WAREHOUSE.database)
    await dialog.getByLabel('Пользователь').fill(WAREHOUSE.username)
    await dialog.getByLabel('Пароль', { exact: true }).fill(WAREHOUSE.secret)
    await dialog.getByRole('button', { name: 'Тест подключения' }).click()
    await expect(dialog.getByText('Права только на чтение')).toBeVisible({ timeout: 30_000 })
    await dialog.getByRole('button', { name: 'Сохранить' }).click()
    await expect(dialog).toBeHidden()

    // Видимые таблицы: guard пропустит только то, что выбрано здесь.
    await page.getByRole('main').getByRole('button', { name: 'Видимые таблицы' }).click()
    const tables = page.getByRole('dialog')
    await tables.getByRole('checkbox', { name: 'shop.orders' }).check()
    await tables.getByRole('checkbox', { name: 'shop.users' }).check()
    await tables.getByRole('button', { name: 'Сохранить' }).click()
    await expect(tables).toBeHidden()
    await expect(page.getByRole('main').getByText('Таблиц: 2')).toBeVisible()

    // Отметить SQL проверенным может только аналитик (раздел 16).
    await page.goto('/settings/members')
    await page.getByRole('button', { name: 'Пригласить' }).click()
    const invite = page.getByRole('dialog')
    await invite.getByLabel('Почты').fill(analyst)
    await invite.getByLabel('Роль').selectOption({ label: 'Аналитик' })
    await invite.getByRole('button', { name: 'Отправить' }).click()
    await expect(invite).toBeHidden()
  })

  test('владелец заводит метрику и её эталонный SQL', async ({ page }) => {
    await signIn(page, owner)
    await page.getByRole('link', { name: 'Каталог метрик' }).click()
    const main = page.getByRole('main')
    await expect(main.getByText('Каталог пуст', { exact: false })).toBeVisible()

    await main.getByRole('button', { name: 'Добавить метрику' }).click()
    const form = page.getByRole('dialog')
    await form.getByLabel('Название').fill('Конверсия в заказ')
    await form.getByLabel('Единица').selectOption({ label: 'Пользователь' })
    await form.getByLabel('Тип').selectOption({ label: 'Доля' })
    await form.getByLabel('Хорошо — это').selectOption({ label: 'выше' })
    await form.getByLabel('Определение').fill('Доля пользователей, сделавших заказ за период')
    await form.getByLabel('Синонимы через запятую').fill('CR, конверсия')
    await form.getByRole('button', { name: 'Сохранить' }).click()
    await expect(form).toBeHidden()

    await expect(main.getByText('Конверсия в заказ')).toBeVisible()
    await expect(main.getByText('Нет SQL')).toBeVisible()

    await main.getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')
    await card.getByLabel('Эталонный SQL').fill(METRIC_SQL)
    // Ассистент пишет SQL только с этапа 4: кнопка на месте и отключена.
    await expect(
      card.getByRole('button', { name: 'Попросить ассистента написать SQL' }),
    ).toBeDisabled()
    await card.getByRole('button', { name: 'Сохранить версию SQL' }).click()

    // Параметры периода сервер разобрал из текста запроса сам.
    await expect(card.getByText('Версия 1')).toBeVisible()
    await expect(card.getByText('Параметры: start, end')).toBeVisible()
    await expect(card.getByText('Нужна проверка', { exact: true })).toBeVisible()
  })

  test('проверка на данных идёт через воркера и возвращает агрегаты', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/settings/metrics')
    await page.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')

    await card.getByRole('button', { name: 'Проверить на данных' }).click()
    await card.getByRole('button', { name: 'Оценить и выполнить' }).click()

    // Выполняет воркер: ждём его ответа, а не мгновенного результата.
    await expect(card.getByText('Запрос выполнен', { exact: false })).toBeVisible({
      timeout: 60_000,
    })
    await expect(card.getByText('Единиц:', { exact: false })).toBeVisible()
    await expect(card.getByText('Значение метрики:', { exact: false })).toBeVisible()
    // Владельцу подпись не предлагают: это право аналитика.
    await expect(card.getByText('Отметить проверенным может только аналитик.')).toBeVisible()
  })

  test('аналитик отмечает SQL проверенным', async ({ page }) => {
    await acceptInvite(page, analyst, 'Анна Аналитик')
    await page.goto('/settings/metrics')
    await page.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')

    await card.getByRole('button', { name: 'Проверить на данных' }).click()
    await card.getByRole('button', { name: 'Оценить и выполнить' }).click()
    await expect(card.getByText('Запрос выполнен', { exact: false })).toBeVisible({
      timeout: 60_000,
    })
    await card.getByRole('button', { name: 'Отметить SQL проверенным' }).click()
    await expect(card.getByText('Версия отмечена проверенной.')).toBeVisible()

    await page.reload()
    await expect(page.getByRole('main').getByText('SQL проверен')).toBeVisible()
  })

  test('владелец добавляет пример запроса, вторая версия показывает разницу', async ({ page }) => {
    await signIn(page, owner)
    await page.getByRole('link', { name: 'Библиотека запросов' }).click()
    const main = page.getByRole('main')

    await main.getByRole('button', { name: 'Добавить пример' }).click()
    const form = page.getByRole('dialog')
    await form.getByLabel('Название').fill('Заказы по статусам')
    await form.getByLabel('Когда применять').fill('Когда нужен срез заказов по статусу')
    await form.getByLabel('SQL').fill(EXAMPLE_SQL)
    await form.getByRole('button', { name: 'Сохранить' }).click()
    await expect(form).toBeHidden()

    // Таблицы разобрал сервер: вручную их никто не вводил.
    await expect(main.getByText('shop.orders')).toBeVisible()

    await main.getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')
    await card.getByLabel('SQL', { exact: true }).fill(EXAMPLE_SQL_V2)
    await card.getByRole('button', { name: 'Сохранить версию' }).click()
    await expect(card.getByText('Версия 2')).toBeVisible()

    await card.getByRole('button', { name: 'Разница с прошлой версией' }).first().click()
    await expect(card.getByText('Разница с версией 1')).toBeVisible()
    // Строка со знаком «+» есть только в разнице: в тексте версии её нет.
    await expect(card.getByText('+WHERE created_at', { exact: false })).toBeVisible()
  })

  test('версию примера тоже проверяют на данных', async ({ page }) => {
    await signIn(page, owner)
    await page.goto('/settings/queries')
    await page.getByRole('main').getByRole('button', { name: 'Открыть' }).click()
    const card = page.getByRole('dialog')

    await card.getByRole('button', { name: 'Проверить на данных' }).click()
    await card.getByRole('button', { name: 'Оценить и выполнить' }).click()
    await expect(card.getByText('Запрос выполнен', { exact: false })).toBeVisible({
      timeout: 60_000,
    })
    // У примера значения метрики нет — только форма ответа и число строк.
    await expect(card.getByText('Строк в ответе:', { exact: false })).toBeVisible()
  })
})
