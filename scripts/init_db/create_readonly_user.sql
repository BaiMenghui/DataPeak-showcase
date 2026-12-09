-- ============================================================
-- 只读账号初始化脚本（阶段 3 安全红线措施 1）
-- 创建 datapeak_reader 只读账号，仅授予业务白名单中的 SELECT 权限。
-- 依据：《DataPeak 项目总规划与执行手册 V2.1》第 6 章
--
-- 密码通过 psql 变量注入，不在本文件中硬编码真实密码。
-- 执行方式（示例）：
--   docker exec -i datapeak-db-1 psql -U datapeak -d datapeak \
--     -v readonly_password="$DB_READONLY_PASSWORD" < create_readonly_user.sql
-- ============================================================

-- 创建只读角色（不存在则创建，密码从 readonly_password 变量注入）
SELECT format('CREATE ROLE datapeak_reader LOGIN PASSWORD %L', :'readonly_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datapeak_reader')\gexec

-- 已存在则更新密码
SELECT format('ALTER ROLE datapeak_reader WITH LOGIN PASSWORD %L', :'readonly_password')
WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datapeak_reader')\gexec

-- 限制角色属性：非超级用户、不可建库/建角色、不继承权限
ALTER ROLE datapeak_reader NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

-- 白名单最小授权
GRANT USAGE ON SCHEMA public TO datapeak_reader;
GRANT SELECT ON users, categories, products, channels, orders, order_items, payments, refunds,
                traffic_sessions, traffic_events, ad_spend,
                inventory_snapshots, shipments TO datapeak_reader;

-- 后续新建表不会自动授权（保证最小权限，纵深防御）
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM datapeak_reader;
