# DataPeak 系统架构

> 阶段 7 交付物。描述系统整体架构、核心链路与安全边界。

## 一、整体架构

```mermaid
graph LR
    User[用户] --> FE["React 前端<br/>Vite + ECharts"]
    FE -->|"POST /query"| API["FastAPI 后端"]
    API --> Agent["LangGraph Agent"]

    subgraph Agent["Agent 工作流（单 Agent）"]
        Intent[Agent Router] -->|新任务或字段更新| Complete{查询条件完整？}
        Intent -->|只换图表类型| Reuse[复用上轮 ChartSpec]
        Complete -->|是| Plan[查询规划]
        Complete -->|否| Clarify[请求补充信息]
        Intent -->|不确定或模型异常| Clarify
        Intent -->|能力介绍或超出范围| Reply[返回产品答复]
        Intent -->|安全拒绝| Reject[安全拒绝]
        Plan --> Context[读 Schema / 指标字典]
        Context --> NL2SQL[生成 SQL 草案]
        NL2SQL --> Guard[SQLGuard 安全校验]
        Guard -->|通过| Exec[只读执行器]
        Guard -->|拒绝| Reject
        Exec --> Analysis[Pandas 分析]
        Analysis --> Report[报告生成]
    end

    Exec --> DB[("PostgreSQL 16<br/>只读账号")]
    LLM[大模型 API] -.-> Intent
    LLM -.-> NL2SQL
    LLM -.-> Report
```

## 二、核心链路（端到端）

```
用户输入
  → Agent Router（类别、置信判断与结构化数据任务）
  → 仅明确的数据查询继续（其他类别直接响应；无法判断则追问）
  → 信息是否完整？（不完整 → 追问）
  → 查询规划
  → 读 Schema + 指标字典
  → LLM 生成 SQL 草案
  → SQLGuard AST 安全校验（拒绝多语句/DDL/DML/SELECT*/越权字段/危险函数）
  → 通过 → 只读账号 + READ ONLY 事务执行（超时 + 行数截断）
  → Pandas 分析（汇总/排名/贡献度，确定性计算）
  → 报告生成（结论/洞察/建议，区分事实/推断/建议）
  → 前端展示（表格 + 图表 + 报告）
  → 记录执行追踪（request_id、节点、耗时、状态）
```

## 三、安全边界（纵深防御）

| 层 | 机制 |
|----|------|
| 路由层 | 请求级拒绝写入或越权意图，低置信度与非法模型输出降级为澄清 |
| 应用层 | SQLGuard：SQLGlot AST + 表/字段白名单 + 函数白名单（deny-by-default） |
| 数据库层 | 独立只读账号 `datapeak_reader`（仅对授权业务表授予 SELECT） |
| 事务层 | `SET TRANSACTION READ ONLY` + `statement_timeout`(5s) |
| 结果层 | 最大返回行数 1000 截断 |
| 启动层 | schema 与白名单不一致拒绝启动；生产环境拒绝占位配置 |

## 四、技术栈

| 层 | 技术 |
|----|------|
| 前端 | React 18 + Vite + ECharts |
| API | FastAPI |
| Agent | LangGraph（单 Agent，带请求分流与只读查询工作流） |
| SQL 校验 | SQLGlot |
| 数据库 | PostgreSQL 16（Docker） |
| 分析 | Pandas |
| 部署 | Docker Compose（db + backend + frontend） |
| CI | GitHub Actions |
| 测试 | pytest（单元 + 集成 + Mock LLM） |
