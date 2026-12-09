from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent import nodes
from app.database.executor import QueryResult, get_readonly_executor
from app.main import app


def test_customer_queries_match_database_and_select_the_right_charts(monkeypatch):
    def no_model():
        raise AssertionError("固定用户经营口径无需模型生成")

    monkeypatch.setattr(nodes, "get_llm_client", no_model)
    monkeypatch.setattr(nodes, "PURCHASE_SQL", nodes.PURCHASE_SQL.replace("CURRENT_DATE", "DATE '2026-11-20'"))
    expected = get_readonly_executor().execute(
        "SELECT COUNT(DISTINCT o.user_id), SUM(p.paid_amount) FROM payments p JOIN orders o ON o.id = p.order_id "
        "WHERE p.status = 'success' AND p.paid_amount > 0 AND o.status <> 'cancelled' "
        "AND p.paid_at >= DATE '2026-11-01' AND p.paid_at < DATE '2026-11-20'"
    ).rows[0]

    with TestClient(app) as client:
        def query(question, session=""):
            response = client.post("/query", json={"question": question, "session_id": session})
            assert response.status_code == 200
            return response.json()

        session = str(uuid4())
        segments = query("本月各渠道的新客和老客分别有多少人，贡献了多少支付金额？", session)
        assert segments["status"] == "ok"
        assert segments["chart_config"]["chart_type"] == "grouped_bar"
        assert [view["unit"] for view in segments["chart_config"]["views"]] == ["人", "元"]
        assert segments["column_labels"]["dimension"] == "渠道"
        assert sum(Decimal(str(row[3])) + Decimal(str(row[4])) for row in segments["rows"]) == expected[1]
        assert segments["analysis"]["customer"]["unique_buyers"] == expected[0]
        assert "user_id" not in segments["columns"]
        followup = query("那上月呢？", session)
        assert followup["answer"].startswith("上月")
        assert followup["column_labels"]["dimension"] == "渠道"
        buyers = query("本月购买用户数是多少？")
        assert buyers["chart_config"]["metric"]["value"] == expected[0]

        repeat = query("本月复购率是多少？")
        assert repeat["rows"][0][0] == expected[0]
        assert repeat["chart_config"]["unit"] == "%"
        assert query("最近6个月复购率趋势")["chart_config"]["chart_type"] == "line"
        snapshot = query("截至上月底购买流失用户数是多少？")
        newly = query("本月新达到90天未购买的客户有多少？")
        assert snapshot["status"] == newly["status"] == "ok"
        assert snapshot["column_labels"]["churned"] == "购买流失存量（人）"
        assert newly["column_labels"]["churned"] == "新增购买流失（人）"
        assert query("截至上月底各地区购买流失用户数是多少？")["chart_config"]["chart_type"] == "horizontal_bar"
        assert query("用户流失率是多少？")["status"] == "clarification"

        retention = query("最近6个月新客购买留存热力图")
        assert retention["chart_config"]["chart_type"] == "heatmap"
        cells = retention["chart_config"]["cells"]
        assert any(cell["rate"] is None and cell["returned"] is None for cell in cells)
        assert any(cell["rate"] is not None for cell in cells)


def test_incomplete_purchase_history_never_returns_a_partial_metric(monkeypatch):
    class TruncatedExecutor:
        def execute(self, sql, *, aggregation_input_limit):
            return QueryResult(truncated=True)

    monkeypatch.setattr(nodes, "get_readonly_executor", TruncatedExecutor)
    response = TestClient(app).post("/query", json={"question": "本月购买用户数是多少？"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "error"
    assert "完整计算上限" in data["answer"]
    assert not data["chart_config"] and not data["rows"]
