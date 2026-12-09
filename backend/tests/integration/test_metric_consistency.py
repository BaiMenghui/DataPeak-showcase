"""指标口径一致性测试（遗留 3）。

验证指标字典（docs/metric-definitions.md）的口径与数据库实际查询结果一致，
确保 NL2SQL Prompt、SQLGuard 校验、评测答案三者同一来源，不让模型猜口径。

- 指标字典正确加载到提示词上下文（同源性）。
- GMV = 有效订单（completed/pending）明细 quantity×unit_price 求和。
- 订单数 = COUNT(DISTINCT)，不能数明细行。
- 退款率 = 退款金额 ÷ 支付金额。

需要数据库容器已启动且数据已导入。
"""
from app.database.executor import get_readonly_executor
from app.services.nl2sql import _load_metric_context


def test_metric_context_loaded():
    """指标字典加载到 NL2SQL 提示词，含核心口径关键词（同源性）。"""
    ctx = _load_metric_context()
    assert ctx, "指标字典不应为空"
    for keyword in ["GMV", "有效订单", "退款率", "客单价", "completed", "pending"]:
        assert keyword in ctx, f"指标字典缺少关键词 {keyword}"


def test_gmv_matches_definition():
    """GMV = 有效订单明细 quantity×unit_price 求和，refunded/cancelled 不计入。"""
    ex = get_readonly_executor()
    result = ex.execute(
        "SELECT SUM(oi.quantity * oi.unit_price) AS gmv "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.id "
        "WHERE o.status IN ('completed', 'pending')"
    )
    gmv = float(result.rows[0][0])
    assert gmv > 0, "GMV 应大于 0"

    # 对比：若错误地计入 cancelled/refunded，结果会不同
    result_all = ex.execute(
        "SELECT SUM(oi.quantity * oi.unit_price) FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.id"
    )
    assert float(result_all.rows[0][0]) >= gmv, "全量金额应不小于有效订单 GMV"


def test_order_count_is_distinct():
    """订单数 = COUNT(DISTINCT o.id)，不能数明细行。"""
    ex = get_readonly_executor()
    orders = ex.execute(
        "SELECT COUNT(DISTINCT o.id) FROM orders o WHERE o.status IN ('completed','pending')"
    ).rows[0][0]
    detail_rows = ex.execute(
        "SELECT COUNT(*) FROM orders o JOIN order_items oi ON oi.order_id = o.id "
        "WHERE o.status IN ('completed','pending')"
    ).rows[0][0]
    assert detail_rows >= orders, "明细行数应不少于去重订单数"


def test_refund_rate_matches_definition():
    """退款率（金额口径）= 成功退款金额 ÷ 成功支付金额，范围在 (0,1)。"""
    ex = get_readonly_executor()
    refund = ex.execute(
        "SELECT COALESCE(SUM(refund_amount), 0) FROM refunds WHERE status = 'success'"
    ).rows[0][0]
    paid = ex.execute(
        "SELECT COALESCE(SUM(paid_amount), 0) FROM payments WHERE status = 'success'"
    ).rows[0][0]
    assert paid > 0, "支付金额应大于 0"
    rate = float(refund) / float(paid)
    assert 0 < rate < 1, f"退款率应在 (0,1) 之间，实际 {rate}"


def test_high_refund_product_exists():
    """高退款异常商品（智能手机）退款金额显著高于其他商品（趋势植入验证）。"""
    ex = get_readonly_executor()
    result = ex.execute(
        "SELECT p.name, COUNT(DISTINCT r.id) AS refund_cnt "
        "FROM products p "
        "JOIN order_items oi ON oi.product_id = p.id "
        "JOIN orders o ON o.id = oi.order_id "
        "LEFT JOIN refunds r ON r.order_id = o.id AND r.status = 'success' "
        "WHERE o.status IN ('completed', 'pending') "
        "GROUP BY p.id, p.name "
        "ORDER BY refund_cnt DESC LIMIT 3"
    )
    top_names = [row[0] for row in result.rows]
    assert "智能手机" in top_names, f"高退款商品应出现在退款 Top3，实际 {top_names}"
