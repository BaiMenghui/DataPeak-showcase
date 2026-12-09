-- Deterministic sample inventory based on the date range of the demo orders.
WITH days AS (
    SELECT generate_series(MIN(order_time)::date, MAX(order_time)::date + 14, '1 day'::interval)::date AS day
    FROM orders
), quantities AS (
    SELECT d.day, w.warehouse, p.id,
           (d.day - DATE '2020-01-01') * 7 + p.id * 13 + w.offset_days AS stock_cycle
    FROM days d CROSS JOIN products p
    CROSS JOIN (VALUES ('华东仓', 0), ('华南仓', 11)) AS w(warehouse, offset_days)
)
INSERT INTO inventory_snapshots (snapshot_date, warehouse, product_id, available_qty)
SELECT day, warehouse, id,
       CASE WHEN stock_cycle % 23 < 2 + id % 8 THEN 0 ELSE 12 + stock_cycle % 157 END
FROM quantities
WHERE stock_cycle % 19 <> 0
ON CONFLICT (snapshot_date, warehouse, product_id) DO NOTHING;

WITH paid AS (
    SELECT o.id, o.channel_id, MIN(p.paid_at) AS paid_at
    FROM orders o JOIN payments p ON p.order_id = o.id
    WHERE p.status = 'success' AND p.paid_amount > 0 AND o.status <> 'cancelled'
    GROUP BY o.id, o.channel_id
), shipped AS (
    SELECT id, CASE WHEN id % 27 = 0 THEN NULL
                   ELSE paid_at + (4 + channel_id * 7 + id % 41) * INTERVAL '1 hour' END AS shipped_at
    FROM paid
)
INSERT INTO shipments (order_id, shipped_at, delivered_at)
SELECT id, shipped_at, CASE WHEN id % 13 = 0 THEN NULL
                            ELSE shipped_at + (24 + id % 70) * INTERVAL '1 hour' END
FROM shipped
ON CONFLICT (order_id) DO NOTHING;
