from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent import nodes
from app.database.executor import get_readonly_executor
from app.main import app


def test_traffic_catalog_works_through_the_api_and_reconciles(monkeypatch):
    def no_model():
        raise AssertionError("已定义的流量、营销指标使用固定查询和业务口径")

    statements_for = nodes.traffic_sql

    def pinned_sql(task):
        return {name: sql.replace("CURRENT_DATE", "DATE '2026-11-20'")
                for name, sql in statements_for(task).items()}

    monkeypatch.setattr(nodes, "traffic_sql", pinned_sql)
    monkeypatch.setattr(nodes, "get_llm_client", no_model)
    expected = get_readonly_executor().execute(
        "SELECT COUNT(DISTINCT s.id) FROM traffic_sessions s JOIN traffic_events e ON e.session_id = s.id "
        "WHERE s.started_at >= DATE '2026-10-01' AND s.started_at < DATE '2026-11-01' "
        "AND e.event_type = 'visit' AND e.occurred_at = s.started_at"
    ).rows[0][0]

    with TestClient(app) as client:
        def query(question, session=""):
            response = client.post("/query", json={"question": question, "session_id": session})
            assert response.status_code == 200
            return response.json()

        session = str(uuid4())
        funnel = query("上月从访问到支付的转化率是多少？哪一步流失最多？", session)
        assert funnel["status"] == "ok" and funnel["sql_valid"]
        assert funnel["chart_config"]["chart_type"] == "funnel"
        counts = [row[1] for row in funnel["rows"]]
        assert counts[0] == expected and counts[0] > counts[-1] > 0
        assert counts == sorted(counts, reverse=True)
        assert "流失最多" in funnel["answer"]
        assert "session_id" not in funnel["columns"]
        grouped = query("按渠道拆分", session)
        assert grouped["chart_config"]["chart_type"] == "grouped_bar"
        assert [sum(row[index] for row in grouped["rows"]) for index in range(1, 5)] == counts
        drop = query("上月哪个渠道加购后流失最严重？")
        assert drop["analysis"]["traffic"]["start_step"] == "加购"
        assert drop["analysis"]["traffic"]["worst_channel"]

        marketing = query("上月各渠道的获客成本和广告投入产出比是多少？")
        assert marketing["status"] == "ok" and marketing["sql_valid"]
        expected_spend = get_readonly_executor().execute(
            "SELECT SUM(amount) FROM ad_spend WHERE spend_date >= DATE '2026-10-01' AND spend_date < DATE '2026-11-01'"
        ).rows[0][0]
        assert sum(Decimal(str(row[1])) for row in marketing["rows"]) == expected_spend
        totals = marketing["analysis"]["traffic"]["totals"]
        assert Decimal(str(totals["roas"])) == (
            Decimal(str(totals["attributed_paid"])) / expected_spend
        ).quantize(Decimal("0.01"))
        card = query("上月ROAS是多少？")
        assert card["chart_config"]["chart_type"] == "metric" and card["chart_config"]["unit"] == "倍"
        write = query("删除广告花费记录")
        assert write["response_type"] == "safety" and not write["sql"]
        pending = str(uuid4())
        assert query("哪个渠道加购后流失最严重？", pending)["status"] == "clarification"
        assert query("上月", pending)["status"] == "ok"
