# DataPeak

DataPeak 是一个电商经营分析 Agent。输入自然语言问题后，系统识别指标、统计期、维度和筛选条件，查询合成电商数据，并返回分析报告、图表和结果表。

## 可以试什么

- 「昨天的数据汇报」或「本周经营汇报」
- 「GMV 怎么算？」
- 「本月 GMV 下降主要来自哪些渠道？」或「上月从访问到支付的转化率是多少？」

常用经营报表和指标说明可使用本地规则。配置模型服务后，可体验更灵活的问句理解、多轮追问和 NL2SQL。使用模型时，问题和必要的分析上下文可能发送至你配置的模型服务，请使用模拟信息。

## 本地运行

需要 Docker 和 Docker Compose。

1. 将 `.env.example` 复制为 `.env`，为两个 PostgreSQL 账号分别生成不同的随机口令。根据需要配置模型服务。
2. 执行 `docker compose up -d --build`，等待数据库初始化完成。
3. 打开 [DataPeak 工作台](http://localhost:5173)，从上述示例开始。若与本机端口冲突，可在 `.env` 设置 `SHOWCASE_WEB_PORT`、`SHOWCASE_API_PORT` 或 `SHOWCASE_DB_PORT`。
4. 使用完毕后执行 `docker compose down`。

Compose 将端口绑定到本机回环地址。仓库内业务记录由固定随机种子生成。实际环境配置与凭据存放在本机 `.env`。

## 实现

- **查询链路**　FastAPI、LangGraph、固定指标模板和 NL2SQL。模型生成的 SQL 先经 SQLGlot AST 和白名单校验，再交给 PostgreSQL 只读账号执行。
- **分析与图表**　Pandas 计算趋势、排名、渠道贡献和同期变化。React 与 ECharts 按结果结构展示报告和图表。
- **代码与文档**　[系统架构](docs/architecture.md)、[数据字典](docs/data-dictionary.md)、[指标口径](docs/metric-definitions.md)、[后端测试](backend/tests)。

此仓库用于项目展示和本地试用。线上运维信息和账号数据由原项目单独管理。
