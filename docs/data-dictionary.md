# DataPeak 数据字典（Data Dictionary）

> 阶段 1 交付物 ｜ 依据《DataPeak 项目总规划与执行手册 V2.1》第 5.1 章 + 下一阶段规划第 15.2 章
> 数据库：PostgreSQL 16（Docker 容器 `datapeak-db-1`，端口 5433）
> 数据均为 synthetic/demo data（固定随机种子 SEED=42 生成），不冒充真实客户数据。

## 一、表总览

| 表名 | 说明 | 行数（演示集） |
|------|------|-------------|
| `users` | 客户（含地区维度） | 500 |
| `categories` | 商品类别 | 6 |
| `products` | 商品（含品牌、成本价） | 60 |
| `channels` | 销售渠道 | 3 |
| `orders` | 订单主表（含渠道） | 2000 |
| `order_items` | 订单明细（含折扣） | 约 4000 |
| `payments` | 支付记录 | 约 1600 |
| `refunds` | 退款记录 | 约 150 |
| `traffic_sessions` | 访问会话及唯一关联订单 | 8,000 |
| `traffic_events` | 访问、浏览商品及加购事件 | 约 18,700 |
| `ad_spend` | 日期及渠道级广告花费 | 约 1,100 |

## 二、ER 关系

- `users` 1 ── n `orders`（一个客户可下多笔订单）
- `orders` 1 ── n `order_items`（一笔订单含多条明细）
- `orders` 1 ── n `payments`（一笔订单对应支付记录）
- `orders` 1 ── n `refunds`（一笔订单可发生退款）
- `products` 1 ── n `order_items`（一个商品出现在多条明细）
- `categories` 1 ── n `products`（一个类别含多个商品）
- `channels` 1 ── n `orders`（一个渠道含多笔订单）
- `traffic_sessions` 1 ── n `traffic_events`（一条会话可出现同类行为多次）
- `traffic_sessions.order_id` 最多关联一笔订单，该订单最多归属一个会话。匿名流量允许用户 ID 为空。
- `ad_spend` 通过渠道和业务日期与访问窗口对齐。

```
users(1) ──< orders(1) ──< order_items >── products(n) >── categories(1)
                  │
                  ├──< payments
                  └──< refunds
channels(1) ──< orders
```

## 三、字段明细

### 1. users（客户表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 客户唯一标识 |
| `name` | VARCHAR(100) | 非空 | 虚拟客户名 |
| `region` | VARCHAR(50) | 非空 | 地区（华东/华北/华南/西南/东北） |
| `created_at` | TIMESTAMP | 默认当前时间 | 注册时间 |

索引：`idx_users_region`

### 2. categories（商品类别表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 类别唯一标识 |
| `name` | VARCHAR(100) | 非空、唯一 | 类别名称 |

### 3. products（商品表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 商品唯一标识 |
| `name` | VARCHAR(200) | 非空 | 商品名称 |
| `category_id` | INTEGER | 外键 → categories.id | 所属类别 |
| `price` | NUMERIC(12,2) | 非空 | 商品标价 |
| `brand` | VARCHAR(100) | 非空、默认'自营' | 品牌 |
| `cost_price` | NUMERIC(12,2) | 非空、默认 0 | 成本价（用于毛利估算） |
| `created_at` | TIMESTAMP | 默认当前时间 | 上架时间 |

索引：`idx_products_category`、`idx_products_brand`

### 4. channels（销售渠道表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 渠道唯一标识 |
| `name` | VARCHAR(50) | 非空、唯一 | 渠道名称（线上商城/线下门店/直播带货） |

### 5. orders（订单主表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 订单唯一标识 |
| `user_id` | INTEGER | 外键 → users.id | 下单客户 |
| `order_time` | TIMESTAMP | 非空 | 下单时间 |
| `status` | VARCHAR(20) | 非空、CHECK | 状态：completed/pending/cancelled/refunded |
| `channel_id` | INTEGER | 外键 → channels.id、默认 1 | 销售渠道 |

索引：`idx_orders_user`、`idx_orders_time`、`idx_orders_status`、`idx_orders_channel`

### 6. order_items（订单明细表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 明细唯一标识 |
| `order_id` | INTEGER | 外键 → orders.id | 所属订单 |
| `product_id` | INTEGER | 外键 → products.id | 商品 |
| `quantity` | INTEGER | 非空、>0 | 购买数量 |
| `unit_price` | NUMERIC(12,2) | 非空 | 成交单价（快照价） |
| `discount_amount` | NUMERIC(12,2) | 非空、默认 0、≥0 | 明细折扣金额 |

索引：`idx_items_order`、`idx_items_product`

### 7. payments（支付表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 支付唯一标识 |
| `order_id` | INTEGER | 外键 → orders.id | 所属订单 |
| `paid_at` | TIMESTAMP | 非空 | 支付时间 |
| `paid_amount` | NUMERIC(12,2) | 非空、≥0 | 支付金额 |
| `status` | VARCHAR(20) | 非空、CHECK | 状态：success/failed/pending |

索引：`idx_payments_order`、`idx_payments_time`

### 8. refunds（退款表）

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | SERIAL | 主键 | 退款唯一标识 |
| `order_id` | INTEGER | 外键 → orders.id | 所属订单 |
| `order_item_id` | INTEGER | 外键 → order_items.id | 退款明细（可空，整单退款时为 NULL） |
| `refund_time` | TIMESTAMP | 非空 | 退款时间 |
| `refund_amount` | NUMERIC(12,2) | 非空、≥0 | 退款金额 |
| `status` | VARCHAR(20) | 非空、CHECK | 状态：success/rejected/pending |

索引：`idx_refunds_order`、`idx_refunds_time`

### 9–11. 流量与广告数据

| 表 | 字段 | 含义 |
|---|---|---|
| `traffic_sessions` | `id`、`user_id`、`channel_id`、`started_at`、`order_id` | 会话标识、可空客户、归属渠道、开始时间及可空的唯一关联订单 |
| `traffic_events` | `session_id`、`event_type`、`occurred_at` | 会话内按时间记录访问 `visit`、商品浏览 `product_view` 和加购 `add_to_cart` |
| `ad_spend` | `spend_date`、`channel_id`、`amount` | 业务日期、归属渠道及金额，日期和渠道的组合唯一 |

流量和广告数据由 `scripts/init_db/seed_traffic.sql` 基于演示订单稳定生成。支付阶段读取 `payments` 表中与会话订单关联的支付记录。

### 库存与履约

| 表 | 主键与字段 | 业务含义 |
|---|---|---|
| `inventory_snapshots` | 主键 `snapshot_date`、`warehouse`、`product_id`；数量 `available_qty` | 某仓某商品某日的可售库存（非负整数）。零是缺货，缺行表示该日库存未知。 |
| `shipments` | 主键 `order_id`；时间 `shipped_at`、`delivered_at` | 当前采用整单履约粒度。已有记录但发货时间为空表示待发货。整条记录缺失表示未知。签收时间须等于或晚于发货时间。 |

`scripts/init_db/seed_operations.sql` 为开发环境提供可重复生成的演示数据。

## 四、状态枚举（业务口径）

### 订单状态（orders.status）

| 状态 | 含义 | 是否计入"有效订单" |
|------|------|------------------|
| `completed` | 已完成 | ✅ 是 |
| `pending` | 待支付/待处理 | ✅ 是（首版按"有效"计入） |
| `cancelled` | 已取消 | ❌ 否 |
| `refunded` | 已退款 | ❌ 否（整单退款不计入销售额） |

### 支付状态（payments.status）

| 状态 | 含义 |
|------|------|
| `success` | 支付成功（计入支付金额） |
| `failed` | 支付失败 |
| `pending` | 待支付 |

### 退款状态（refunds.status）

| 状态 | 含义 |
|------|------|
| `success` | 退款成功（计入退款金额） |
| `rejected` | 退款被拒 |
| `pending` | 退款处理中 |
