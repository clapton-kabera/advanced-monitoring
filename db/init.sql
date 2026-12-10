-- Runs once, the first time the Postgres container starts with an empty volume.

CREATE TABLE IF NOT EXISTS products (
    id          SERIAL PRIMARY KEY,
    sku         TEXT UNIQUE NOT NULL,
    name        TEXT NOT NULL,
    price_cents INT  NOT NULL,
    stock       INT  NOT NULL CHECK (stock >= 0)
);

CREATE TABLE IF NOT EXISTS orders (
    id           SERIAL PRIMARY KEY,
    sku          TEXT NOT NULL,
    quantity     INT  NOT NULL,
    amount_cents INT  NOT NULL,
    status       TEXT NOT NULL,              -- PAID | PAYMENT_FAILED
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO products (sku, name, price_cents, stock) VALUES
    ('BOOK-001', 'Observability Engineering (book)', 4500, 10000000),
    ('MUG-002',  'Coffee Mug',                       1200, 10000000),
    ('TEE-003',  'T-Shirt',                          2000, 10000000)
ON CONFLICT (sku) DO NOTHING;
