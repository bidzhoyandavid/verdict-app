-- Тестовое хранилище клиента: минимальная витрина для проверки коннектора
-- (этап 2, шаг 3). Данные синтетические, людей и компаний за ними нет.
CREATE SCHEMA shop;

CREATE TABLE shop.users (
    id          bigint PRIMARY KEY,
    email       text NOT NULL,
    phone       text,
    country     text NOT NULL,
    created_at  timestamptz NOT NULL
);
COMMENT ON TABLE shop.users IS 'Покупатели';
COMMENT ON COLUMN shop.users.country IS 'Код страны по ISO 3166-1 alpha-2';

CREATE TABLE shop.orders (
    id          bigint PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES shop.users (id),
    amount      numeric(12, 2) NOT NULL,
    status      text NOT NULL,
    created_at  timestamptz NOT NULL
);
COMMENT ON TABLE shop.orders IS 'Заказы';

CREATE TABLE shop.experiment_assignment (
    user_id      bigint NOT NULL REFERENCES shop.users (id),
    experiment   text NOT NULL,
    variant      text NOT NULL,
    assigned_at  timestamptz NOT NULL,
    PRIMARY KEY (experiment, user_id)
);
COMMENT ON TABLE shop.experiment_assignment IS 'Назначения пользователей в группы теста';

INSERT INTO shop.users (id, email, phone, country, created_at)
SELECT n,
       'user' || n || '@example.test',
       '+1000000' || lpad(n::text, 4, '0'),
       (ARRAY['AE', 'DE', 'KZ'])[1 + n % 3],
       now() - (n || ' hours')::interval
FROM generate_series(1, 2000) AS n;

INSERT INTO shop.orders (id, user_id, amount, status, created_at)
SELECT n,
       1 + n % 2000,
       (10 + n % 90)::numeric,
       (ARRAY['paid', 'refunded', 'pending'])[1 + n % 3],
       now() - (n || ' minutes')::interval
FROM generate_series(1, 5000) AS n;

INSERT INTO shop.experiment_assignment (user_id, experiment, variant, assigned_at)
SELECT n, 'checkout-2026', CASE WHEN n % 2 = 0 THEN 'control' ELSE 'variant' END,
       now() - (n || ' minutes')::interval
FROM generate_series(1, 2000) AS n;

-- Пользователь только на чтение: его данные Verdict и получает (D2, S3).
-- Роль может пережить пересоздание схемы: заводим её, только если её нет.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'verdict_ro') THEN
        CREATE USER verdict_ro WITH PASSWORD 'demo read only 42';
    END IF;
END
$$;
GRANT CONNECT ON DATABASE shop TO verdict_ro;
GRANT USAGE ON SCHEMA shop TO verdict_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA shop TO verdict_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA shop GRANT SELECT ON TABLES TO verdict_ro;
