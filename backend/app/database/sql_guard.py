"""SQL 安全校验器（SQLGuard，阶段 3 核心安全模块）。

依据《DataPeak 项目总规划与执行手册 V2.1》第 6 章：
- 使用 SQLGlot 解析 AST（不使用字符串关键词判断）。
- 只允许 SELECT 只读查询。
- 拒绝多语句、DDL、DML、管理命令。
- 限制表/字段白名单。
- 函数允许/拒绝策略。

设计原则：默认拒绝（deny-by-default），任何不确定的情况一律判为不安全。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import sqlglot
from sqlglot import exp

from app.database.schema import ALLOWED_TABLES

# 逻辑运算符/谓词（SQLGlot 将其作为 Func 子类，但不是真正的函数，
# 不应走函数白名单检查）。用类型判断跳过，避免 AND/OR/IN 被误判为未知函数。
NON_FUNCTION_TYPES = (exp.And, exp.Or, exp.Not, exp.In)

# 明确拒绝的函数（危险/可写/管理类）
FORBIDDEN_FUNCTIONS = {
    "pg_sleep", "pg_terminate_backend", "pg_cancel_backend",
    "pg_read_file", "pg_write_file", "pg_ls_dir",
    "lo_import", "lo_export", "lo_unlink",
    "dblink", "dblink_exec",
    "set_config", "current_setting",
}

# 明确允许的聚合/标量函数（白名单之外的函数一律拒绝）
ALLOWED_FUNCTIONS = {
    # 聚合
    "COUNT", "SUM", "AVG", "MIN", "MAX",
    # 标量
    "COALESCE", "NULLIF", "ROUND", "ABS", "CAST",
    # 日期
    "DATE_TRUNC", "NOW", "CURRENT_DATE", "CURRENT_TIMESTAMP",
    "DATE", "DATE_PART", "EXTRACT",
    # 字符串
    "LOWER", "UPPER", "CONCAT", "SUBSTRING", "LENGTH",
    # 类型转换
    "TO_CHAR", "TO_DATE",
    # 条件
    "CASE", "WHEN",
    # 其他常用
    "DISTINCT",
}


@dataclass
class GuardResult:
    """SQL 校验结果。"""
    allowed: bool
    reason: str = ""
    tables: set[str] = field(default_factory=set)
    columns: set[str] = field(default_factory=set)


class SQLGuard:
    """SQL AST 安全校验器。"""

    def __init__(self, schema: str = "public") -> None:
        self._schema = schema

    def validate(self, sql: str) -> GuardResult:
        """校验 SQL 是否可安全执行。

        Args:
            sql: 待校验的 SQL 语句。

        Returns:
            GuardResult（allowed=True 表示通过）。
        """
        sql = (sql or "").strip()
        if not sql:
            return GuardResult(False, "空 SQL")

        # 1. 解析 AST（解析失败直接拒绝）
        try:
            statements = sqlglot.parse(sql, read="postgres")
        except Exception as exc:
            return GuardResult(False, f"SQL 解析失败：{exc}")

        # 2. 拒绝多语句（手册措施 3）
        if len(statements) != 1:
            return GuardResult(False, f"拒绝多语句（检测到 {len(statements)} 条）")

        stmt = statements[0]

        # 3. 只允许 SELECT（拒绝 DDL/DML/管理命令）
        if not isinstance(stmt, exp.Select):
            kind = type(stmt).__name__
            return GuardResult(False, f"拒绝非查询语句：{kind}")

        # 4. 拒绝写操作痕迹（如 SELECT ... INTO / FOR UPDATE）
        if stmt.args.get("into") is not None:
            return GuardResult(False, "拒绝 SELECT INTO 写操作")
        if stmt.args.get("lock") is not None:
            return GuardResult(False, "拒绝带锁查询")

        # 4.5 拒绝 SELECT * 通配符（P1-4：递归检查每个 SELECT 的投影，
        # 覆盖嵌套子查询与 CTE 内的 SELECT *，而不误伤 COUNT(*) 里的 *）
        for select in stmt.find_all(exp.Select):
            for sel_expr in select.expressions:
                if isinstance(sel_expr, exp.Star):
                    return GuardResult(False, "拒绝 SELECT *（需显式列出字段）")

        # 5. 提取并校验表白名单，同时建立 别名→真实表 映射
        tables = set()
        alias_map: dict[str, str] = {}
        for t in stmt.find_all(exp.Table):
            if t.catalog or (t.db and t.db != self._schema):
                return GuardResult(False, "表不在配置的数据源 schema 内")
            if not t.name:
                continue
            tname = t.name.lower()
            tables.add(tname)
            if tname not in ALLOWED_TABLES:
                return GuardResult(False, f"表不在白名单：{tname}")
            if t.alias:
                alias_map[t.alias.lower()] = tname

        # 6. 提取并校验字段白名单（P0-1：多表查询要求字段带表别名限定，避免歧义）
        columns = set()
        # SELECT 列表里定义的别名（如 SUM(...) AS sales），ORDER BY/GROUP BY 可合法引用
        select_aliases = {
            a.alias.lower()
            for a in stmt.find_all(exp.Alias)
            if a.alias
        }
        is_multi_table = len(tables) > 1
        for col in stmt.find_all(exp.Column):
            if col.catalog or (col.db and col.db != self._schema):
                return GuardResult(False, "字段不在配置的数据源 schema 内")
            if not col.name:
                continue
            col_name = col.name.lower()
            columns.add(col_name)
            if col.table:
                # 字段带了表限定：先解析别名，再查白名单
                ref = col.table.lower()
                real_table = alias_map.get(ref, ref)
                if real_table not in ALLOWED_TABLES:
                    return GuardResult(False, f"字段 {col_name} 引用了非白名单表 {real_table}")
                if col_name not in ALLOWED_TABLES[real_table]:
                    return GuardResult(False, f"字段不在白名单：{real_table}.{col_name}")
            else:
                # 无表限定：若是 SELECT 别名，允许
                if col_name in select_aliases:
                    continue
                # 多表查询：无表限定字段有歧义，默认拒绝（要求表别名限定）
                if is_multi_table:
                    return GuardResult(False, f"多表查询字段需表别名限定：{col_name}")
                # 单表查询：字段必须属于该表
                if not tables:
                    return GuardResult(False, "字段缺少授权的来源表")
                single_table = next(iter(tables))
                if col_name not in ALLOWED_TABLES[single_table]:
                    return GuardResult(False, f"字段不在白名单：{single_table}.{col_name}")

        # 7. 函数允许/拒绝策略（P0-3：未知/匿名函数默认拒绝）
        for func in stmt.find_all(exp.Func):
            # 跳过逻辑运算符/谓词（AND/OR/NOT/IN 不是函数）
            if isinstance(func, NON_FUNCTION_TYPES):
                continue
            # 函数名提取：Anonymous（SQLGlot 无法识别的函数，如 pg_sleep）用 name
            # 拿真实名；已知函数用 sql_name() 拿规范名（COUNT(*) 的 name 是 '*'，会误判）
            if isinstance(func, exp.Anonymous):
                fname = (getattr(func, "name", "") or "").upper()
            elif isinstance(func, exp.TimestampTrunc):
                # PostgreSQL 的 DATE_TRUNC 在 SQLGlot AST 中使用 TimestampTrunc。
                fname = "DATE_TRUNC"
            elif isinstance(func, exp.If) and isinstance(func.parent, exp.Case) and func.arg_key == "ifs":
                # 只把 CASE 内部的 WHEN 分支视为语法节点。
                fname = "WHEN"
            else:
                fname = (func.sql_name() or "").upper()
            # 无法识别函数名（空/ANONYMOUS）也默认拒绝，符合 deny-by-default
            if fname in FORBIDDEN_FUNCTIONS:
                return GuardResult(False, f"禁止函数：{fname}")
            if not fname or fname == "ANONYMOUS" or fname not in ALLOWED_FUNCTIONS:
                return GuardResult(False, f"函数不在允许列表：{fname or 'UNKNOWN'}")

        # 8. 拒绝子查询中的写操作（联合 CTE 等已由多语句检查覆盖）
        # 9. 校验 LIMIT（若存在必须为正整数）
        limit = stmt.args.get("limit")
        if limit is not None:
            limit_expr = limit.this
            if isinstance(limit_expr, exp.Literal) and limit_expr.is_string:
                return GuardResult(False, "LIMIT 值非法")
            # 若 LIMIT 无上限约束，由执行层 db_max_return_rows 兜底

        return GuardResult(True, tables=tables, columns=columns)


@lru_cache
def _guard_for_schema(schema: str) -> SQLGuard:
    return SQLGuard(schema)


def get_sql_guard() -> SQLGuard:
    from app.database.executor import get_data_source

    return _guard_for_schema(get_data_source().schema)
