-- 按现有订单稳定生成演示漏斗和广告投入。第二次执行保留已有记录。
INSERT INTO traffic_sessions (id, user_id, channel_id, started_at, order_id)
SELECT 'demo-order-' || o.id, o.user_id, o.channel_id, o.order_time - INTERVAL '25 minutes', o.id
FROM orders o
ON CONFLICT DO NOTHING;

INSERT INTO traffic_sessions (id, user_id, channel_id, started_at)
SELECT 'demo-visit-' || o.id || '-' || slot.number, NULL, o.channel_id,
       o.order_time - slot.number * INTERVAL '1 hour'
FROM orders o CROSS JOIN generate_series(1, 3) AS slot(number)
ON CONFLICT DO NOTHING;

INSERT INTO traffic_events (session_id, event_type, occurred_at)
SELECT s.id, 'visit', s.started_at
FROM traffic_sessions s WHERE s.id LIKE 'demo-order-%' OR s.id LIKE 'demo-visit-%'
ON CONFLICT DO NOTHING;

INSERT INTO traffic_events (session_id, event_type, occurred_at)
SELECT s.id, 'product_view', s.started_at + INTERVAL '3 minutes'
FROM traffic_sessions s
WHERE s.id LIKE 'demo-order-%'
   OR (s.id LIKE 'demo-visit-%' AND MOD(ASCII(RIGHT(MD5(s.id), 1)), 10) < 7)
ON CONFLICT DO NOTHING;

INSERT INTO traffic_events (session_id, event_type, occurred_at)
SELECT s.id, 'add_to_cart', s.started_at + INTERVAL '10 minutes'
FROM traffic_sessions s
WHERE s.id LIKE 'demo-order-%'
   OR (s.id LIKE 'demo-visit-%' AND MOD(ASCII(RIGHT(MD5(s.id), 1)), 10) < 2 + MOD(s.channel_id, 3))
ON CONFLICT DO NOTHING;

INSERT INTO traffic_events (session_id, event_type, occurred_at)
SELECT v.session_id, 'product_view', v.occurred_at + INTERVAL '1 minute'
FROM traffic_events v
WHERE v.event_type = 'product_view'
  AND (v.session_id LIKE 'demo-order-%' OR v.session_id LIKE 'demo-visit-%')
  AND MOD(ASCII(RIGHT(MD5(v.session_id), 1)), 10) = 0
  AND EXISTS (
      SELECT 1 FROM traffic_sessions s
      WHERE s.id = v.session_id AND v.occurred_at = s.started_at + INTERVAL '3 minutes'
  )
ON CONFLICT DO NOTHING;

INSERT INTO ad_spend (spend_date, channel_id, amount)
SELECT day.value::date, c.id,
       ROUND(45 + 12 * c.id + MOD(EXTRACT(DOY FROM day.value)::integer + c.id, 11) * 4.5, 2)
FROM channels c CROSS JOIN generate_series(
    (SELECT MIN(s.started_at)::date FROM traffic_sessions s WHERE s.id LIKE 'demo-%'),
    (SELECT MAX(s.started_at)::date FROM traffic_sessions s WHERE s.id LIKE 'demo-%'),
    INTERVAL '1 day'
) AS day(value)
ON CONFLICT DO NOTHING;
