"""会话存储单元测试（阶段 4 扩展：多轮上下文）。

测试 SessionStore 的确定性功能：保存、读取、裁剪、上下文构建。
不依赖模型，纯逻辑测试。
"""
from app.agent.session import MAX_HISTORY, SessionStore, build_result_preview


def test_append_and_get():
    store = SessionStore()
    store.append("s1", "问题1", "SELECT 1", [["a", 1]], "答案1")
    history = store.get_history("s1")
    assert len(history) == 1
    assert history[0]["question"] == "问题1"
    assert history[0]["result_preview"] == [["a", 1]]


def test_history_is_isolated_by_session():
    store = SessionStore()
    store.append("s1", "问题1", "", [], "答案1")
    store.append("s2", "问题2", "", [], "答案2")
    assert len(store.get_history("s1")) == 1
    assert len(store.get_history("s2")) == 1
    assert store.get_history("s1")[0]["question"] == "问题1"


def test_history_is_trimmed_to_max():
    store = SessionStore()
    for i in range(MAX_HISTORY + 3):
        store.append("s1", f"问题{i}", "", [], f"答案{i}")
    history = store.get_history("s1")
    assert len(history) == MAX_HISTORY
    # 只保留最近轮次
    assert history[-1]["question"] == f"问题{MAX_HISTORY + 2}"


def test_build_context_empty():
    store = SessionStore()
    assert store.build_context("nonexistent") == ""


def test_build_context_contains_recent():
    store = SessionStore()
    store.append("s1", "最近30天销售额最高的3个商品", "SELECT ... LIMIT 3", [["无线蓝牙耳机", 798]], "答案")
    ctx = store.build_context("s1")
    assert "最近30天销售额最高的3个商品" in ctx
    assert "无线蓝牙耳机" in ctx


def test_build_result_preview_limits_rows():
    rows = [["a", 1], ["b", 2], ["c", 3], ["d", 4], ["e", 5]]
    preview = build_result_preview(rows, limit=3)
    assert len(preview) == 3
    assert preview[0] == ["a", 1]
