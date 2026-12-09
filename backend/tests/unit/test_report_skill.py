from types import SimpleNamespace

from app.agent import report_skill
from app.agent.state import new_state


def _report(state):
    return report_skill.build_report_skill().invoke(state)["report"]


def test_report_keeps_the_existing_business_evidence_and_chart():
    state = new_state("上月访问到支付转化", "req-report")
    fact = {"text": "流失会话 30 个。", "evidence": {"row_numbers": [1, 2], "period": "上月"}}
    state.update(
        intent={"traffic_metric": "funnel", "time_range": "上月", "metrics": ["转化率"], "dimensions": []},
        analysis={"traffic": {
            "period_start": "2026-10-01", "period_end_exclusive": "2026-11-01", "observed_through": "2026-11-22",
        }},
        traffic_summary={
            "period_start": "2026-10-01", "period_end_exclusive": "2026-11-01",
            "overall_counts": [50, 20, 10, 4], "conversion": 8, "start_step": "访问", "end_step": "成功支付",
        },
        query_plan={"source": "traffic_catalog"},
        query_columns=["step", "sessions"],
        query_result=[["访问", 50], ["浏览", 20], ["加购", 10], ["成功支付", 4]],
        chart_config={"chart_type": "funnel", "title": "访问漏斗"},
        business_insight={"facts": [fact]},
    )
    report = _report(state)
    assert report["status"] == "ready" and report["narrative_source"] == "verified"
    assert report["scope"]["period_start"] == "2026-10-01"
    assert report["scope"]["period_end_exclusive"] == "2026-11-01"
    assert report["evidence"] == [fact]
    assert report["result"] == {"row_count": 4, "chart_type": "funnel", "chart_title": "访问漏斗", "chart_reason": ""}


def test_empty_query_still_has_a_report_with_the_requested_scope():
    state = new_state("最近1天GMV是多少", "req-empty")
    state.update(
        intent={"time_range": "最近1天"},
        analysis={"is_empty": True},
        chart_config={"chart_type": "none", "reason": "无数据"},
    )
    report = _report(state)
    assert report["status"] == "empty"
    assert report["scope"]["time_range"] == "最近1天"
    assert report["result"]["row_count"] == 0
    assert report["result"]["chart_reason"] == "无数据"
    assert report["limitations"]


def test_invalid_model_narrative_preserves_results_and_coverage_notice(monkeypatch):
    client = SimpleNamespace(chat=lambda *args, **kwargs: {
        "json": {"conclusion": "结果解读", "insights": "应当是一个列表"},
    })
    monkeypatch.setattr(report_skill, "get_llm_client", lambda: client)
    state = new_state("统计用户", "req-fallback")
    state.update(
        query_plan={"source": "model"},
        query_result=[["自营", 12]],
        query_columns=["region", "count"],
        query_truncated=True,
        analysis={"row_count": 1},
        chart_config={"chart_type": "bar"},
    )
    result = report_skill.build_report_skill().invoke(state)
    report = result["report"]
    assert report["narrative_source"] == "fallback"
    assert report["conclusion"] == "查询成功，共返回 1 行数据。"
    assert any("返回行数上限" in line for line in report["limitations"])
    assert result["query_result"] == [["自营", 12]]
    assert report["result"]["chart_type"] == "bar"
    assert not result["final_error"]
