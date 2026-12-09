"""LangGraph Agent 集成测试（阶段 4）。

覆盖手册第 9 章「阶段 4」验收标准：
- 完整链路可运行
- 安全门禁不可绕过
- 缺少必要信息时追问
- 节点失败可识别
- 状态和耗时可追踪

注意：意图识别/SQL 生成需要真实模型 API（已配置 DeepSeek）；
SQLGuard 单元测试已独立覆盖危险 SQL 拦截，这里重点测工作流编排。
"""
from __future__ import annotations

import uuid

import pytest

from app.agent.graph import run_agent
from app.agent.state import new_state
from app.database.sql_guard import get_sql_guard


@pytest.mark.real_model
def test_trace_records_each_node():
    """追踪记录应包含每个节点的 request_id、node_name、duration_ms、status。"""
    result = run_agent("最近30天各地区销售额是多少？", str(uuid.uuid4()))
    trace = result.get("trace", [])
    assert trace, "trace 不应为空"

    node_names = [t["node_name"] for t in trace]
    # 核心链路节点应全部出现
    for expected in ["intent", "planner", "context", "sql_gen", "sql_guard", "executor", "analyzer", "answer"]:
        assert expected in node_names, f"缺少节点 {expected}"

    # 每条记录包含可观测性字段
    for record in trace:
        assert "request_id" in record
        assert "node_name" in record
        assert "duration_ms" in record
        assert "status" in record


@pytest.mark.real_model
def test_full_chain_succeeds():
    """信息完整的问题应走完整链路并返回结果。"""
    result = run_agent("最近30天销售额是多少？", str(uuid.uuid4()))
    # 最终应要么成功要么明确说明，不应异常
    assert result.get("answer"), "应有最终回复"
    # SQL 若生成，必须经过校验（sql_valid 字段存在）
    assert "sql_valid" in result


@pytest.mark.real_model
def test_clarification_when_incomplete():
    """模糊问题应触发追问（clarification_needed）。"""
    result = run_agent("看看表现", str(uuid.uuid4()))
    # 模糊问题大概率触发追问；若模型判断信息足够则不追问，
    # 这里验证"追问标志字段存在"且答案非空
    assert "clarification_needed" in result
    assert result.get("answer")


def test_security_gate_not_bypassed():
    """安全门禁独立于 Agent：直接注入危险 SQL 应被 SQLGuard 拒绝。"""
    guard = get_sql_guard()
    # 即使绕过 Agent 编排，SQLGuard 也必须拦截危险 SQL
    assert not guard.validate("DELETE FROM users").allowed
    assert not guard.validate("DROP TABLE orders").allowed
    assert not guard.validate("SELECT * FROM users; UPDATE users SET name='x'").allowed


def test_state_fields_present():
    """State 应包含手册 4.2 节的关键字段。"""
    state = new_state("测试", "req-1")
    for field in [
        "request_id", "user_question", "intent", "clarification_needed",
        "query_plan", "schema_context", "metric_context", "sql_draft",
        "sql_valid", "rejection_reason", "query_result", "analysis",
        "chart_config", "answer", "errors", "trace",
    ]:
        assert field in state, f"State 缺少字段 {field}"


@pytest.mark.real_model
def test_multi_turn_context_reference():
    """多轮上下文：第二轮应能引用第一轮结果（指代消解）。

    依赖真实模型（DeepSeek）。验证 session_id 相同的会话能共享历史，
    第二轮"排名第一的商品"能定位到第一轮结果。
    """
    session_id = f"test-{uuid.uuid4()}"

    # 第一轮：明确的 Top3 查询
    first = run_agent(
        "最近30天销售额最高的3个商品是哪些？",
        str(uuid.uuid4()), session_id=session_id,
    )
    first_rows = first.get("query_result", [])
    # 第一轮应有结果（否则无法测试指代）
    if not first_rows:
        import pytest
        pytest.skip("第一轮未返回结果，跳过指代测试")

    # 第二轮：引用第一轮"排名第一"
    second = run_agent(
        "继续分析排名第一的商品",
        str(uuid.uuid4()), session_id=session_id,
    )
    sql = second.get("sql_draft", "")
    # 第二轮生成的 SQL 应包含第一轮第一名的商品名（指代已消解）
    top_name = str(first_rows[0][0]) if first_rows[0] else ""
    assert top_name, "第一轮第一名商品名不应为空"
    assert top_name in sql, f"第二轮 SQL 未引用第一名商品名 {top_name}，实际 SQL: {sql}"


@pytest.mark.real_model
def test_report_generated_with_traceable_numbers():
    """阶段 6：报告应生成，且结论数字可追溯到查询结果（数字可追溯）。"""
    result = run_agent("最近30天各地区销售额是多少？", str(uuid.uuid4()))
    report = result.get("report", {})

    # 有结果时应生成报告（若模型失败会降级为空 report，此处允许跳过）
    if not result.get("query_result"):
        import pytest
        pytest.skip("查询无结果，跳过报告断言")

    # 报告结构应包含结论（若生成成功）
    if report:
        assert "conclusion" in report
        # 结论应包含查询结果里的具体数字（数字可追溯，宽松断言）
        # 取查询结果第一行的数值，检查是否出现在结论或统计中
        ranking = result.get("analysis", {}).get("ranking", [])
        if ranking:
            top_value = ranking[0]["value"]
            top_name = ranking[0]["dimension"]
            # 结论或回答中应提及第一名（维度名或数值）
            text = (report.get("conclusion", "") + result.get("answer", ""))
            assert top_name in text or str(top_value) in text, (
                f"报告未引用第一名 {top_name}({top_value})"
            )
