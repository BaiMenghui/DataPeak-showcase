"""DataPeak 模拟数据质量检查脚本（阶段 1 扩充版）。

检查项：主外键完整性、空值、金额/数量范围、时间范围、状态枚举合法性。
所有检查应返回 0 行异常（或符合预期的范围），否则标记 FAIL。

用法：
    cd backend
    .venv/Scripts/python.exe ../scripts/seed/check_data_quality.py
"""
from __future__ import annotations

import os
import sys

import psycopg

# (检查项, SQL, 预期结果判断函数)
# 预期：返回单行单列，值为 0 表示无异常（或由 fn 判断）
CHECKS: list[tuple[str, str, str]] = [
    # 主外键完整性
    ("孤儿订单明细（order_items.order_id 无对应订单）",
     "SELECT count(*) FROM order_items oi LEFT JOIN orders o ON o.id = oi.order_id WHERE o.id IS NULL", "zero"),
    ("孤儿订单明细（order_items.product_id 无对应商品）",
     "SELECT count(*) FROM order_items oi LEFT JOIN products p ON p.id = oi.product_id WHERE p.id IS NULL", "zero"),
    ("孤儿订单（orders.user_id 无对应用户）",
     "SELECT count(*) FROM orders o LEFT JOIN users u ON u.id = o.user_id WHERE u.id IS NULL", "zero"),
    ("孤儿订单（orders.channel_id 无对应渠道）",
     "SELECT count(*) FROM orders o LEFT JOIN channels c ON c.id = o.channel_id WHERE c.id IS NULL", "zero"),
    ("孤儿支付（payments.order_id 无对应订单）",
     "SELECT count(*) FROM payments p LEFT JOIN orders o ON o.id = p.order_id WHERE o.id IS NULL", "zero"),
    ("孤儿退款（refunds.order_id 无对应订单）",
     "SELECT count(*) FROM refunds r LEFT JOIN orders o ON o.id = r.order_id WHERE o.id IS NULL", "zero"),
    ("孤儿商品（products.category_id 无对应类别）",
     "SELECT count(*) FROM products p LEFT JOIN categories c ON c.id = p.category_id WHERE c.id IS NULL", "zero"),
    # 空值检查
    ("订单明细数量为空或非正",
     "SELECT count(*) FROM order_items WHERE quantity IS NULL OR quantity <= 0", "zero"),
    ("订单明细单价为空或非正",
     "SELECT count(*) FROM order_items WHERE unit_price IS NULL OR unit_price <= 0", "zero"),
    ("支付金额为负",
     "SELECT count(*) FROM payments WHERE paid_amount < 0", "zero"),
    ("退款金额为负",
     "SELECT count(*) FROM refunds WHERE refund_amount < 0", "zero"),
    ("折扣金额为负",
     "SELECT count(*) FROM order_items WHERE discount_amount < 0", "zero"),
    ("商品成本价为空或为负",
     "SELECT count(*) FROM products WHERE cost_price IS NULL OR cost_price < 0", "zero"),
    # 时间范围
    ("订单时间超过 13 个月",
     "SELECT count(*) FROM orders WHERE order_time < NOW() - INTERVAL '13 months' OR order_time > NOW()", "zero"),
    ("支付时间早于订单时间超过 3 天",
     "SELECT count(*) FROM payments p JOIN orders o ON o.id = p.order_id WHERE p.paid_at < o.order_time - INTERVAL '3 days'", "zero"),
    ("退款时间早于订单时间",
     "SELECT count(*) FROM refunds r JOIN orders o ON o.id = r.order_id WHERE r.refund_time < o.order_time", "zero"),
    # 状态枚举合法性（CHECK 约束已兜底，此处复验）
    ("非法订单状态",
     "SELECT count(*) FROM orders WHERE status NOT IN ('completed','pending','cancelled','refunded')", "zero"),
    ("非法支付状态",
     "SELECT count(*) FROM payments WHERE status NOT IN ('success','failed','pending')", "zero"),
    ("非法退款状态",
     "SELECT count(*) FROM refunds WHERE status NOT IN ('success','rejected','pending')", "zero"),
]


def main() -> None:
    host = os.environ.get("DB_HOST", "localhost")
    port = int(os.environ.get("DB_PORT", "5433"))
    user = os.environ.get("POSTGRES_USER", "datapeak")
    password = os.environ.get("POSTGRES_PASSWORD", "datapeak_dev_password")
    db = os.environ.get("POSTGRES_DB", "datapeak")

    conn = psycopg.connect(host=host, port=port, dbname=db, user=user, password=password)
    cur = conn.cursor()

    print("=" * 60)
    print("DataPeak 数据质量检查")
    print("=" * 60)
    failed = 0
    for name, sql, expect in CHECKS:
        cur.execute(sql)
        val = cur.fetchone()[0]
        if expect == "zero":
            ok = val == 0
        else:
            ok = True
        status = "✅ OK" if ok else f"❌ FAIL（异常 {val} 行）"
        if not ok:
            failed += 1
        print(f"{status}  {name}")

    # 汇总统计
    cur.execute("SELECT (SELECT count(*) FROM orders), (SELECT count(*) FROM order_items), "
                "(SELECT count(*) FROM payments), (SELECT count(*) FROM refunds)")
    o, oi, p, r = cur.fetchone()
    print("-" * 60)
    print(f"汇总：订单 {o} / 明细 {oi} / 支付 {p} / 退款 {r}")
    print(f"结果：{'全部通过' if failed == 0 else f'{failed} 项异常'}")
    conn.close()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
