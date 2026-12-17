-- Тестовое хранилище клиента в ClickHouse (этап 2, шаг 3). Данные синтетические.
CREATE DATABASE IF NOT EXISTS shop;

CREATE TABLE shop.events
(
    event_id   UInt64,
    user_id    UInt64,
    name       LowCardinality(String) COMMENT 'Название события',
    ts         DateTime,
    experiment LowCardinality(String),
    variant    LowCardinality(String),
    revenue    Decimal(12, 2)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (ts, user_id)
COMMENT 'События продукта';

INSERT INTO shop.events
SELECT number,
       1 + number % 2000,
       ['view', 'add_to_cart', 'purchase'][1 + number % 3],
       now() - toIntervalMinute(number),
       'checkout-2026',
       if(number % 2 = 0, 'control', 'variant'),
       toDecimal64(10 + number % 90, 2)
FROM numbers(50000);

-- Пользователь только на чтение: readonly = 1 запрещает запись самой базе,
-- а не только нашему разбору SQL (правило 15.1, tech-spec 4).
-- readonly = 2: читать можно, писать нельзя, менять настройки сеанса можно.
-- При readonly = 1 база запретила бы и `max_execution_time`, то есть наши лимиты.
CREATE USER IF NOT EXISTS verdict_ro IDENTIFIED WITH plaintext_password BY 'demo read only 42'
    SETTINGS readonly = 2;
GRANT SELECT ON shop.* TO verdict_ro;
