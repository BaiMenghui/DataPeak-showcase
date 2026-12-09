from datetime import date, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent import nodes
from app.agent.operations_analysis import aggregate_operations
from app.agent.operations_metrics import resolve_operations_task
from app.database.executor import QueryResult, get_readonly_executor
from app.main import app


def test_inventory_distinguishes_zero_missing_and_other_warehouse():
    first = date(2026, 11, 18)
    second, third = first + timedelta(days=1), first + timedelta(days=2)
    inputs = {
        "items": QueryResult(rows=[
            ["华东仓", 1, "商品甲", first, third, second],
            ["华东仓", 2, "商品乙", first, third, second],
            ["华东仓", 3, "商品丙", first, third, second],
            ["华南仓", 1, "商品甲", first, third, second],
        ]),
        "snapshots": QueryResult(rows=[
            ["华东仓", 1, first, 0],
            ["华东仓", 2, first, 9],
            ["华东仓", 2, second, 0],
            ["华南仓", 1, first, 0],
            ["华南仓", 1, second, 0],
        ]),
    }
    question = "过去30天，华东仓缺货天数最多的5个商品是什么？"
    result, summary = aggregate_operations(resolve_operations_task(question), inputs)
    assert sorted(result.rows) == sorted([["商品甲", 1, 1, 1], ["商品乙", 1, 0, 2]])
    assert summary == {"missing": 3, "observed": 3, "stockouts": 2, "all_missing_items": 1}
    trend, _ = aggregate_operations(resolve_operations_task("最近30天华东仓商品甲库存趋势"), inputs)
    assert trend.rows == [[first.isoformat(), 0], [second.isoformat(), None]]


def test_fulfillment_handles_sla_boundary_and_tracking_coverage():
    now = datetime(2026, 11, 20, 12)
    paid = now - timedelta(hours=72)
    history = [
        ["自营", paid, 1, paid + timedelta(hours=48), now],  # on time at the exact boundary
        ["自营", paid, 2, paid + timedelta(hours=49), now + timedelta(hours=1)],  # late, unsigned
        ["自营", paid, 3, None, None],  # overdue and still awaiting shipment
        ["自营", paid, 4, now + timedelta(hours=1), None],  # future shipment does not count yet
        ["自营", now - timedelta(hours=48), 5, None, None],  # not yet overdue
        ["自营", now - timedelta(hours=24), 6, None, None],  # immature
        ["自营", paid, None, None, None],  # unknown fulfillment
        ["自营", paid, 8, paid - timedelta(hours=1), None],  # invalid chronology
    ]
    inputs = {"orders": QueryResult(rows=[[*order, now] for order in history])}
    sla, summary = aggregate_operations(resolve_operations_task("最近30天各渠道的48小时按时发货率是多少？"), inputs)
    assert sla.rows == [["自营", 25.0, 75.0, 4]]
    assert summary == {"paid_orders": 8, "tracked_orders": 6, "unknown_orders": 2}
    backlog, _ = aggregate_operations(resolve_operations_task("有多少订单超过48小时还没发货"), inputs)
    assert backlog.rows == [[2]]
    signature, _ = aggregate_operations(resolve_operations_task("最近30天订单签收率是多少？"), inputs)
    assert signature.rows == [[50.0, 1, 2]]


def test_operations_api_and_charts_match_database(monkeypatch):
    def no_model():
        raise AssertionError("已定义的库存履约指标必须使用固定业务口径")

    statements_for = nodes.operations_sql

    def pinned_sql(task):
        return {
            name: sql.replace("CURRENT_DATE", "DATE '2026-11-20'")
            .replace("CURRENT_TIMESTAMP", "TIMESTAMP '2026-11-20 12:00:00'")
            for name, sql in statements_for(task).items()
        }

    monkeypatch.setattr(nodes, "operations_sql", pinned_sql)
    monkeypatch.setattr(nodes, "get_llm_client", no_model)
    connection = get_readonly_executor()
    expected_rank = connection.execute("""
        SELECT p.name, SUM(CASE WHEN s.available_qty = 0 THEN 1 ELSE 0 END) AS zero_days,
               30 - COUNT(*), COUNT(*)
        FROM inventory_snapshots s JOIN products p ON p.id = s.product_id
        WHERE s.warehouse = '华东仓' AND s.snapshot_date >= DATE '2026-10-21'
          AND s.snapshot_date < DATE '2026-11-20'
        GROUP BY p.id, p.name
        HAVING SUM(CASE WHEN s.available_qty = 0 THEN 1 ELSE 0 END) > 0
        ORDER BY zero_days DESC, p.name COLLATE "C", p.id LIMIT 5
    """).rows
    expected_backlog = connection.execute("""
        SELECT COUNT(DISTINCT o.id)
        FROM orders o JOIN shipments s ON s.order_id = o.id JOIN payments p ON p.order_id = o.id
        WHERE o.status <> 'cancelled' AND p.status = 'success' AND p.paid_amount > 0
          AND p.paid_at < TIMESTAMP '2026-11-18 12:00:00'
          AND (s.shipped_at IS NULL OR s.shipped_at > TIMESTAMP '2026-11-20 12:00:00')
    """).rows

    with TestClient(app) as client:
        def query(question, session=""):
            response = client.post("/query", json={"question": question, "session_id": session})
            assert response.status_code == 200
            return response.json()

        rank = query("过去30天，华东仓缺货天数最多的5个商品是什么？")
        assert rank["status"] == "ok" and rank["sql_valid"]
        assert len(expected_rank) == 5 and rank["rows"] == expected_rank
        assert rank["chart_config"]["chart_type"] == "horizontal_bar"
        current = query("今天华东仓哪些商品缺货？")
        assert {row[3] for row in current["rows"]} == {"缺货", "缺快照"}
        trend = query("最近30天华东仓智能手机可售库存趋势")
        assert trend["chart_config"]["chart_type"] == "line"
        assert len(trend["rows"]) == 30 and None in trend["chart_config"]["series"][0]["data"]
        speed = query("最近30天哪个渠道发货最慢？")
        assert speed["chart_config"]["chart_type"] == "horizontal_bar"
        assert [row[1] for row in speed["rows"]] == sorted((row[1] for row in speed["rows"]), reverse=True)
        assert query("最近30天平均发货时长趋势")["chart_config"]["chart_type"] == "line"
        sla = query("最近30天各渠道的48小时按时发货率是多少？")
        assert sla["chart_config"]["chart_type"] == "grouped_bar"
        assert all(round(row[1] + row[2], 2) == 100 and row[3] > 0 for row in sla["rows"])
        session = str(uuid4())
        backlog = query("有多少订单超过48小时还没发货", session)
        assert backlog["chart_config"]["chart_type"] == "metric" and backlog["rows"] == expected_backlog
        assert backlog["rows"][0][0] > 0
        split = query("按渠道拆分", session)
        assert sum(row[1] for row in split["rows"]) == backlog["rows"][0][0]
        write = query("删除库存快照记录")
        assert write["response_type"] == "safety" and not write["sql"]
        assert query("哪些商品缺货？")["status"] == "clarification"
