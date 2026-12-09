"""第 7.1 批通过正常 API 与演示 PostgreSQL 验收。"""
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent import metric_catalog, nodes
from app.agent.graph import run_with_history
from app.api.routes import query_payload
from app.main import app


def test_catalog_routes_business_questions_and_charts(monkeypatch):
    def no_model():
        raise AssertionError("目录中的明确问法应使用固定查询和结果说明")

    monkeypatch.setattr(nodes, "get_llm_client", no_model)
    period_bounds = metric_catalog.period_bounds

    def seed_period_bounds(period):
        bounds = period_bounds(period)
        return tuple(value.replace("CURRENT_DATE", "DATE '2026-11-20'") for value in bounds) if bounds else None

    monkeypatch.setattr(metric_catalog, "period_bounds", seed_period_bounds)
    with TestClient(app) as client:
        def query(question, session=""):
            response = client.post("/query", json={"question": question, "session_id": session})
            assert response.status_code == 200
            return response.json()

        waterfall = query("本月GMV下降主要来自哪些渠道？")
        assert waterfall["status"] == "ok"
        assert waterfall["chart_config"]["chart_type"] == "waterfall"
        contribution = waterfall["analysis"]["contribution"]
        assert sum(Decimal(channel["change"]) for channel in contribution["items"]) == (
            Decimal(contribution["current_total"]) - Decimal(contribution["comparison_total"])
        )
        trace = [node["node_name"] for node in waterfall["trace"]]
        assert trace.index("data_query_skill") < trace.index("data_analysis_skill") < trace.index("answer")
        explicit = query("本月 GMV 较上月变化了多少，主要来自哪些渠道？")
        assert explicit["analysis"]["contribution"] == contribution
        assert "变化率" in explicit["answer"]
        current, prior = (Decimal(contribution[key]) for key in ("current_total", "comparison_total"))
        assert Decimal(contribution["change_rate"]) == round((current - prior) / prior * 100, 2)
        assert explicit["chart_config"]["steps"][-1]["value"] == float(current)
        assert waterfall["sql_valid"]
        for period, total in (("本月", "current_total"), ("上月", "comparison_total")):
            standalone = query(f"{period}GMV是多少？")
            assert Decimal(contribution[total]) == Decimal(str(standalone["rows"][0][0]))

        ranking = query("最近30天退款金额最高的10个商品是什么？")
        assert ranking["chart_config"]["chart_type"] == "horizontal_bar"
        values = [row[1] for row in ranking["rows"]]
        assert 1 <= len(values) <= 10 and values == sorted(values, reverse=True)
        assert "整单退款" in ranking["report"]["limitations"][0]

        session = str(uuid4())
        grouped = query("各地区本月和上月的订单量分别是多少？", session)
        assert grouped["chart_config"]["chart_type"] == "grouped_bar"
        assert grouped["column_labels"]["metric_current"] == "本月 订单量（笔）"
        assert [entry["data"][0] for entry in grouped["chart_config"]["series"]] == grouped["rows"][0][1:]
        assert len(grouped["analysis"]["comparison"][0]["rows"]) == len(grouped["rows"])
        for row, values in zip(grouped["rows"], grouped["analysis"]["comparison"][0]["rows"]):
            assert int(values["change"]) == row[1] - row[2]
        followup = query("按渠道拆分", session)
        assert followup["chart_config"]["chart_type"] == "grouped_bar"
        assert "dimension_2" in followup["columns"]
        assert sum(row[2] for row in followup["rows"]) == sum(row[1] for row in grouped["rows"])
        assert query("按渠道拆开", session)["rows"] == followup["rows"]

        session = str(uuid4())
        base = query("最近30天销量最高的10个商品", session)
        assert base["status"] == "ok" and base["chart_config"]["chart_type"] == "horizontal_bar"
        east = query("只看华东", session)
        assert east["status"] == "ok" and "u.region = '华东'" in east["sql"]
        prior_month = query("那上个月呢？", session)
        assert prior_month["status"] == "ok" and "u.region = '华东'" in prior_month["sql"]
        assert "INTERVAL '1 month'" in prior_month["sql"]
        assert query("只看前99名", session)["status"] == "clarification"
        class QueryTimeout(Exception):
            sqlstate = "57014"

        def fail_query():
            raise QueryTimeout("internal connection details")

        with monkeypatch.context() as failure:
            failure.setattr(nodes, "get_readonly_executor", fail_query)
            assert query("那本月呢？", session)["status"] == "error"
        five = query("只看前五名", session)
        assert five["status"] == "ok" and five["rows"] == prior_month["rows"][:5]
        compared = query("和本月比较", session)
        assert compared["status"] == "ok" and compared["sql_valid"]
        assert compared["columns"] == ["dimension", "metric_current", "metric_comparison"]
        assert [row[:2] for row in compared["rows"]] == five["rows"]

        natural = query("上个月华东销量前五的商品")
        assert natural["status"] == "ok" and natural["rows"] == five["rows"]
        session = str(uuid4())
        assert query("最近30天销量最高的10个商品", session)["status"] == "ok"
        combined = query("只看华东，换成上个月，前五名", session)
        assert combined["status"] == "ok" and combined["rows"] == natural["rows"]
        assert combined["report"]["scope"]["filters"] == ["地区=华东"]
        assert combined["report"]["scope"]["time_range"] == "上个月"
        conflict = query("只看华南，只看华北", session)
        assert conflict["status"] == "clarification" and not conflict["sql"]
        reranked = query("同样条件，按GMV重新排", session)
        expected = query("上个月华东GMV最高的5个商品")
        assert reranked["status"] == "ok" and reranked["rows"] == expected["rows"]
        assert reranked["report"]["scope"]["metrics"] == ["GMV"]
        assert reranked["report"]["scope"]["filters"] == ["地区=华东"]
        assert reranked["chart_config"]["chart_type"] == "horizontal_bar"
        assert "SUM(i.quantity * i.unit_price)" in reranked["sql"]
        assert query("同样条件，按GMV重新排")["status"] == "clarification"

        card = query("最近30天GMV是多少？")
        assert card["chart_config"]["chart_type"] == "metric"
        assert card["chart_config"]["metric"]["value"] == card["rows"][0][0]
        for metric in ("销量", "成功支付金额", "客单价", "取消率", "金额退款率", "订单退款率"):
            assert query(f"最近30天{metric}是多少？")["chart_config"]["chart_type"] == "metric"

        ambiguous = query("最近30天的退款率是多少？")
        assert ambiguous["status"] == "clarification" and not ambiguous["sql"]
        funnel = query("上月广告曝光到支付的转化率是多少？")
        assert funnel["response_type"] == "unsupported" and not funnel["sql"]
        assert all(word in funnel["answer"] for word in ("曝光", "点击"))


def test_public_timeout_message_contains_only_safe_retry_help():
    response = query_payload({
        "final_error": True,
        "last_db_error": "查询超时，请缩小查询范围",
        "sql_draft": "internal query details",
    }, public_demo=True, identifier="incident-test")
    assert response == {
        "status": "error",
        "answer": "查询超过了等待时间。可以重试，或把统计范围缩短为最近 7 天。",
        "incident_id": "incident-test",
    }


def test_daily_report_uses_the_catalog_and_keeps_the_same_day_on_every_metric(monkeypatch):
    def no_model(*args, **kwargs):
        raise AssertionError("经营日报应只走固定指标目录")

    monkeypatch.setattr(nodes, "get_llm_client", no_model)
    monkeypatch.setattr(nodes, "get_nl2sql_service", no_model)
    period_bounds = metric_catalog.period_bounds

    def fixed_day_bounds(period):
        bounds = period_bounds(period)
        return tuple(value.replace("CURRENT_DATE", "DATE '2026-11-01'") for value in bounds) if bounds else None

    monkeypatch.setattr(metric_catalog, "period_bounds", fixed_day_bounds)
    with TestClient(app) as client:
        session = str(uuid4())

        def query(question):
            response = client.post("/query", json={"question": question, "session_id": session})
            assert response.status_code == 200
            return response.json()

        daily = query("昨天的数据汇报")
        assert daily["status"] == "ok" and daily["sql_valid"]
        assert daily["columns"] == ["report_date", "orders", "gmv", "paid_amount", "refund_amount"]
        date, *values = daily["rows"][0]
        assert date == "2026-10-31"
        assert any(value > 0 for value in values)
        for label, value in zip(("订单量", "GMV", "成功支付金额", "退款金额"), values):
            single = query(f"最近1天{label}是多少？")
            assert single["status"] == "ok"
            expected = (single["rows"][0][0] or 0) if single["rows"] else 0
            assert Decimal(str(value)) == Decimal(str(expected))
        assert [view["unit"] for view in daily["chart_config"]["views"]] == ["笔", "元"]

        assert query("昨天的数据情况")["rows"] == daily["rows"]
        assert query("经营日报")["rows"] == daily["rows"]
        recent = query("前三天的数据情况")
        assert recent["status"] == "ok" and recent["sql_valid"]
        assert recent["columns"] == ["report_date", "report_end", "orders", "gmv", "paid_amount", "refund_amount"]
        assert recent["rows"][0][:2] == ["2026-10-29", "2026-11-01"]
        assert recent["report"]["scope"]["time_range"] == "最近3天"
        assert recent["report"]["scope"]["period_end_exclusive"] == "2026-11-01"
        assert recent["chart_config"]["labels"] == ["最近3天"]
        assert [view["unit"] for view in recent["chart_config"]["views"]] == ["笔", "元"]
        for label, value in zip(("订单量", "GMV", "成功支付金额", "退款金额"), recent["rows"][0][2:]):
            independent = query(f"最近3天{label}是多少？")
            assert Decimal(str(value)) == Decimal(str(independent["rows"][0][0] or 0))
        assert query("过去3天数据情况")["rows"] == recent["rows"]
        assert query("最近三天经营汇报")["rows"] == recent["rows"]
        short = query("前三天的数据")
        assert short["rows"] == recent["rows"]
        gmv = query("GMV")
        assert gmv["status"] == "ok" and gmv["rows"] == [[recent["rows"][0][3]]]
        assert gmv["standard_question"] == "统计期为最近3天，统计GMV。"
        assert query("换个问题，GMV")["status"] == "clarification"
        reversed_order = query("最近3天")
        assert reversed_order["status"] == "ok" and reversed_order["rows"] == gmv["rows"]

        old = run_with_history("GMV", "recovery", session, [
            {"question": "前三天的数据", "task": {"metrics": [], "time_range": ""}, "complete": False},
            {"question": "GMV", "task": {"metrics": ["GMV"]}, "complete": False},
        ])
        assert old["sql_valid"] and old["query_result"] == gmv["rows"]

        assert query("前三天的数据")["status"] == "ok"
        assert query("那前五天呢？")["rows"][0][:2] == ["2026-10-27", "2026-11-01"]
        assert not metric_catalog.resolve_daily_report("本月前三天的数据情况")

        previous_day = query("那前天呢？")
        assert previous_day["rows"][0][0] == "2026-10-30"
        assert query("按渠道拆分")["status"] == "clarification"
        assert "今天尚未结束" in query("今日经营日报")["report"]["limitations"][-1]

        def empty_day_bounds(period):
            bounds = period_bounds(period)
            return tuple(value.replace("CURRENT_DATE", "DATE '2000-01-01'") for value in bounds) if bounds else None

        monkeypatch.setattr(metric_catalog, "period_bounds", empty_day_bounds)
        assert query("昨日经营日报")["rows"] == [["1999-12-31", 0, 0, 0, 0]]


def test_period_reports_compare_equal_complete_days(monkeypatch):
    def no_model(*args, **kwargs):
        raise AssertionError("经营周报和月报应使用固定查询")

    monkeypatch.setattr(nodes, "get_llm_client", no_model)
    monkeypatch.setattr(nodes, "get_nl2sql_service", no_model)
    today = "2026-11-06"

    def seeded_sql(task):
        return metric_catalog.period_report_sql(task).replace("CURRENT_DATE", f"DATE '{today}'")

    monkeypatch.setattr(nodes, "period_report_sql", seeded_sql)
    with TestClient(app) as client:
        session = str(uuid4())

        def query(question):
            response = client.post("/query", json={"question": question, "session_id": session})
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "ok" and data["sql_valid"]
            return data

        week = query("本周经营汇报")
        assert week["rows"][0][:4] == ["2026-11-02", "2026-11-06", "2026-10-26", "2026-10-30"]
        assert week["chart_config"]["labels"] == ["本周", "上周同期"]
        assert [view["unit"] for view in week["chart_config"]["views"]] == ["笔", "元"]
        assert len(week["analysis"]["comparison"]) == 4
        for pair in week["analysis"]["comparison"]:
            value = pair["rows"][0]
            assert Decimal(value["change"]) == Decimal(value["current"]) - Decimal(value["comparison"])
            if Decimal(value["comparison"]) == 0:
                assert value["change_rate"] is None

        month = query("那本月呢？")
        assert month["rows"][0][:4] == ["2026-11-01", "2026-11-06", "2026-10-01", "2026-10-06"]
        assert month["chart_config"]["labels"] == ["本月", "上月同期"]

        today = "2026-03-31"
        shorter_month = query("本月经营汇报")
        assert shorter_month["rows"][0][:4] == ["2026-03-01", "2026-03-29", "2026-02-01", "2026-03-01"]

        today = "2026-11-23"
        new_week = query("经营周报")
        assert "暂未累计完整自然日" in new_week["answer"]
        assert new_week["rows"][0][:4] == ["2026-11-23", "2026-11-23", "2026-11-16", "2026-11-16"]
