import { useState } from 'react'
import ResultTable from './ResultTable.jsx'
import ChartPanel from '../charts/ChartPanel.jsx'
import PeriodComparison, { ComparisonPeriods, getPeriodComparison } from './PeriodComparison.jsx'

const CHART_LABELS = {
  bar: '柱状图',
  horizontal_bar: '条形图',
  grouped_bar: '分组柱状图',
  line: '折线图',
  pie: '环形图',
  waterfall: '瀑布图',
  heatmap: '热力图',
  funnel: '漏斗图',
  metric: '指标卡',
}
const PERIOD_TITLES = { 本周: '经营周报', 本月: '经营月报' }

export default function QueryReport({ msg }) {
  // 图表类型：默认后端推荐，用户可切换（仅当有图表数据时）
  const [selectedChartType, setChartType] = useState(null)

  const chartKind = msg.chart_config?.chart_type || msg.chart_config?.type
  const availableTypes = msg.chart_config?.available_types || (chartKind ? [chartKind] : [])
  const chartType = availableTypes.includes(selectedChartType) ? selectedChartType : chartKind
  const hasChart = chartKind && chartKind !== 'none'
  const verifiedFacts = msg.report?.evidence || msg.businessInsight?.facts || []

  const scope = msg.report?.scope
  const period = getPeriodComparison(msg)
  const chartConfig = period && msg.chart_config?.views ? {
    ...msg.chart_config,
    views: msg.chart_config.views.map(view => view.unit === '元' ? { ...view, label: '金额' } : view),
  } : msg.chart_config
  const chart = hasChart && !period?.empty && <section className="query-chart" aria-label="分析图表">
    {availableTypes.length > 1 && (
      <div className="chart-toolbar" role="group" aria-label="图表类型">
        {availableTypes.map((kind) => (
          <button key={kind} type="button" aria-pressed={chartType === kind}
            className={`chart-type-btn ${chartType === kind ? 'active' : ''}`}
            onClick={() => setChartType(kind)}>{CHART_LABELS[kind] || kind}</button>
        ))}
      </div>
    )}
    <ChartPanel chartConfig={chartConfig} type={chartType} />
  </section>
  return (
    <article aria-label={scope ? '业务分析报告' : '查询回复'}>
      {scope && (
        <header className="report-header">
          <h2>{period ? PERIOD_TITLES[period.currentTitle] || '经营同期对比' : '业务分析报告'}</h2>
          {msg.standard_question && <p className="report-scope">理解为「{msg.standard_question}」</p>}
          <div className="report-scope">
            {(!period || period.empty) && scope.time_range && <span>统计期 {scope.time_range}</span>}
            {(!period || period.empty) && scope.comparison_time_range && <span>对比期 {scope.comparison_time_range}</span>}
            {scope.period_start && scope.period_end_exclusive
              ? <span>实际范围 {scope.period_start} 至 {scope.period_end_exclusive}（不含）</span>
              : scope.observed_through && <span>观察截至 {scope.observed_through}</span>}
            {scope.warehouse && <span>仓库 {scope.warehouse}</span>}
            {scope.product && <span>商品 {scope.product}</span>}
            {scope.dimensions?.length > 0 && <span>按{scope.dimensions.join('、')}分组</span>}
            {scope.filters?.length > 0 && <span>{scope.filters.join('、')}</span>}
          </div>
          {period && <ComparisonPeriods period={period} />}
        </header>
      )}
      <div className="answer">
        {msg.report?.narrative_source === "model" && <span className="report-answer-kind">模型解读</span>}
        {msg.report?.conclusion || msg.answer}
      </div>
      {period && chart}
      {period ? (!period.empty && <PeriodComparison period={period} />) : <ResultTable
        columns={msg.columns}
        columnLabels={msg.column_labels}
        rows={msg.rows}
        comparison={msg.analysis?.comparison}
      />}
      {!period && chart}
      {chartKind === 'none' && msg.rows?.length > 0 && msg.chart_config.reason && (
        <p className="chart-note">{msg.chart_config.reason}</p>
      )}

      {msg.analysis?.summary && !['metric', 'waterfall'].includes(chartKind) && (
        <div className="analysis-summary">
          {Object.entries(msg.analysis.summary).map(([col, stat]) => (
            <div key={col} className="stat-item">
              <span className="stat-label">{msg.column_labels?.[col] || col}</span>
              <span className="stat-value">
                合计 {formatNum(stat.sum)} · 均值 {formatNum(stat.mean)}
              </span>
            </div>
          ))}
        </div>
      )}

      {msg.report &&
        (msg.report.insights?.length > 0 ||
          msg.report.recommendations?.length > 0 ||
          msg.report.limitations?.length > 0) && (
          <div className="report">
            {msg.report.insights?.length > 0 && (
              <div className="report-section">
                <div className="report-title">💡 洞察</div>
                <ul className="report-list">
                  {verifiedFacts.length > 0
                    ? verifiedFacts.map(({ text, evidence }, i) => (
                      <li key={i}>
                        {!msg.answer?.includes(text) && text}
                        <details className="insight-evidence">
                          <summary>{msg.answer?.includes(text) ? '查看流失依据' : '查看依据'}</summary>
                          <p>{evidence.period} · 表格第 {evidence.row_numbers.join('、')} 行</p>
                        </details>
                      </li>
                    ))
                    : msg.report.insights.map((text, i) => <li key={i}>{text}</li>)}
                </ul>
              </div>
            )}
            {msg.report.recommendations?.length > 0 && (
              <div className="report-section">
                <div className="report-title">🎯 建议</div>
                <ul className="report-list">
                  {msg.report.recommendations.map((x, i) => (
                    <li key={i}>{x}</li>
                  ))}
                </ul>
              </div>
            )}
            {msg.report.limitations?.length > 0 && (
              <div className="report-section">
                <div className="report-title">⚠️ 数据限制</div>
                <ul className="report-list">
                  {msg.report.limitations.map((x, i) => (
                    <li key={i}>{x}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
    </article>
  )
}

function formatNum(n) {
  if (n === null || n === undefined) return '—'
  return Number.isInteger(n) ? String(n) : Number(n).toFixed(2)
}
