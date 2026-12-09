-- ============================================================
-- DataPeak 数据库建表脚本（阶段 1 扩充版）
-- 依据：《DataPeak 项目总规划与执行手册》第 5.1 章 + 下一阶段规划第 15 章
-- 核心交易表和流量、营销明细表。
-- 金额统一用 NUMERIC，状态用 CHECK 约束枚举，避免浮点存货币。
-- 所有数据均为 synthetic/demo data，不含真实客户隐私。
-- ============================================================

-- 1. 用户/客户表
CREATE TABLE IF NOT EXISTS users (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    region      VARCHAR(50)  NOT NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 2. 商品类别表
CREATE TABLE IF NOT EXISTS categories (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE
);

-- 3. 商品表（新增 brand 品牌、cost_price 成本价，用于毛利估算）
CREATE TABLE IF NOT EXISTS products (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(200) NOT NULL,
    category_id INTEGER      NOT NULL REFERENCES categories(id),
    price       NUMERIC(12, 2) NOT NULL,
    brand       VARCHAR(100) NOT NULL DEFAULT '自营',
    cost_price  NUMERIC(12, 2) NOT NULL DEFAULT 0,
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 4. 销售渠道表
CREATE TABLE IF NOT EXISTS channels (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(50) NOT NULL UNIQUE
);

-- 5. 订单主表（新增 channel_id 渠道）
CREATE TABLE IF NOT EXISTS orders (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER      NOT NULL REFERENCES users(id),
    order_time  TIMESTAMP    NOT NULL,
    status      VARCHAR(20)  NOT NULL DEFAULT 'completed'
        CHECK (status IN ('completed', 'pending', 'cancelled', 'refunded')),
    channel_id  INTEGER      NOT NULL DEFAULT 1 REFERENCES channels(id)
);

-- 6. 订单明细表（新增 discount_amount 折扣金额，用于 GMV 净额）
CREATE TABLE IF NOT EXISTS order_items (
    id              SERIAL PRIMARY KEY,
    order_id        INTEGER      NOT NULL REFERENCES orders(id),
    product_id      INTEGER      NOT NULL REFERENCES products(id),
    quantity        INTEGER      NOT NULL CHECK (quantity > 0),
    unit_price      NUMERIC(12, 2) NOT NULL,
    discount_amount NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0)
);

-- 7. 支付表
CREATE TABLE IF NOT EXISTS payments (
    id             SERIAL PRIMARY KEY,
    order_id       INTEGER      NOT NULL REFERENCES orders(id),
    paid_at        TIMESTAMP    NOT NULL,
    paid_amount    NUMERIC(12, 2) NOT NULL CHECK (paid_amount >= 0),
    status         VARCHAR(20)  NOT NULL DEFAULT 'success'
        CHECK (status IN ('success', 'failed', 'pending'))
);

-- 8. 退款表
CREATE TABLE IF NOT EXISTS refunds (
    id             SERIAL PRIMARY KEY,
    order_id       INTEGER      NOT NULL REFERENCES orders(id),
    order_item_id  INTEGER      REFERENCES order_items(id),
    refund_time    TIMESTAMP    NOT NULL,
    refund_amount  NUMERIC(12, 2) NOT NULL CHECK (refund_amount >= 0),
    status         VARCHAR(20)  NOT NULL DEFAULT 'success'
        CHECK (status IN ('success', 'rejected', 'pending'))
);

-- 9. 流量会话。一个订单最多归属一个会话，避免重复计算支付和归因金额。
CREATE TABLE IF NOT EXISTS traffic_sessions (
    id          VARCHAR(80) PRIMARY KEY,
    user_id     INTEGER REFERENCES users(id),
    channel_id  INTEGER NOT NULL REFERENCES channels(id),
    started_at  TIMESTAMP NOT NULL,
    order_id    INTEGER UNIQUE REFERENCES orders(id)
);

-- 10. 会话行为。每次发生都保留时间，同一阶段的重复事件由漏斗计算去重。
CREATE TABLE IF NOT EXISTS traffic_events (
    session_id  VARCHAR(80) NOT NULL REFERENCES traffic_sessions(id) ON DELETE CASCADE,
    event_type  VARCHAR(20) NOT NULL CHECK (event_type IN ('visit', 'product_view', 'add_to_cart')),
    occurred_at TIMESTAMP NOT NULL,
    PRIMARY KEY (session_id, event_type, occurred_at)
);

-- 11. 广告花费按日期、渠道归集。
CREATE TABLE IF NOT EXISTS ad_spend (
    spend_date  DATE NOT NULL,
    channel_id  INTEGER NOT NULL REFERENCES channels(id),
    amount      NUMERIC(12, 2) NOT NULL CHECK (amount >= 0),
    PRIMARY KEY (spend_date, channel_id)
);

-- 12. 仓库与商品的日可售库存快照。
CREATE TABLE IF NOT EXISTS inventory_snapshots (
    snapshot_date DATE NOT NULL,
    warehouse VARCHAR(100) NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products(id),
    available_qty INTEGER NOT NULL CHECK (available_qty >= 0),
    PRIMARY KEY (snapshot_date, warehouse, product_id)
);

-- 13. 整单履约。已记录且发货时间为空时，订单仍在待发货。
CREATE TABLE IF NOT EXISTS shipments (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    shipped_at TIMESTAMP,
    delivered_at TIMESTAMP,
    CHECK (delivered_at IS NULL OR (shipped_at IS NOT NULL AND delivered_at >= shipped_at))
);

-- ============================================================
-- 索引（提升关联查询与维度过滤性能）
-- ============================================================
CREATE INDEX IF NOT EXISTS idx_users_region        ON users(region);
CREATE INDEX IF NOT EXISTS idx_products_category   ON products(category_id);
CREATE INDEX IF NOT EXISTS idx_products_brand      ON products(brand);
CREATE INDEX IF NOT EXISTS idx_orders_user         ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_orders_time         ON orders(order_time);
CREATE INDEX IF NOT EXISTS idx_orders_status       ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_channel      ON orders(channel_id);
CREATE INDEX IF NOT EXISTS idx_items_order         ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_items_product       ON order_items(product_id);
CREATE INDEX IF NOT EXISTS idx_payments_order      ON payments(order_id);
CREATE INDEX IF NOT EXISTS idx_payments_time       ON payments(paid_at);
CREATE INDEX IF NOT EXISTS idx_refunds_order       ON refunds(order_id);
CREATE INDEX IF NOT EXISTS idx_refunds_time        ON refunds(refund_time);
CREATE INDEX IF NOT EXISTS idx_traffic_start       ON traffic_sessions(started_at);
CREATE INDEX IF NOT EXISTS idx_traffic_channel     ON traffic_sessions(channel_id);
