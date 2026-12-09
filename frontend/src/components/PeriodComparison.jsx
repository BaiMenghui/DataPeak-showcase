const dateColumns = ['report_date', 'report_end', 'prior_date', 'prior_end']
const metricLabels = { orders: '订单量', gmv: 'GMV', paid_amount: '成功支付金额', refund_amount: '退款金额' }
const numberFormatters = new Map()

export function getPeriodComparison({ columns, rows, analysis, report }) {
  if (rows?.length !== 1 || !dateColumns.every(column => columns?.includes(column))) return null
  const comparison = analysis?.comparison
  if (!comparison?.length) return null
  const metrics = comparison.flatMap(metric => {
    const key = metric.current_column?.replace(/_current$/, '')
    const pair = metric.rows?.[0]
    return Object.hasOwn(metricLabels, key) && pair ? [{
      key, label: metricLabels[key], unit: key === 'orders' ? '笔' : '元', ...pair,
    }] : []
  })
  if (!metrics.length) return null
  const dates = Object.fromEntries(dateColumns.map(column => [column, rows[0][columns.indexOf(column)]]))
  if (!dateColumns.every(column => dates[column])) return null
  return {
    dates, metrics, empty: dates.report_date === dates.report_end,
    currentTitle: report?.scope?.time_range || '本期',
    priorTitle: report?.scope?.comparison_time_range || '对比期',
  }
}

function format(value, digits, signed = false) {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  const key = `${digits}:${signed}`
  if (!numberFormatters.has(key)) {
    numberFormatters.set(key, new Intl.NumberFormat('zh-CN', { minimumFractionDigits: digits,
      maximumFractionDigits: digits, signDisplay: signed ? 'exceptZero' : 'auto' }))
  }
  return numberFormatters.get(key).format(value)
}

export function ComparisonPeriods({ period }) {
  const { dates, currentTitle, priorTitle, empty } = period
  if (empty) return null
  return <div className="report-scope comparison-periods">
    <span>{currentTitle} {dates.report_date} 至 {dates.report_end}</span>
    <span>{priorTitle} {dates.prior_date} 至 {dates.prior_end}</span>
    <span>结束日不计入</span>
  </div>
}

export default function PeriodComparison({ period }) {
  return (
    <div className="result-table-wrap period-comparison" role="region" aria-label="经营同期指标对比" tabIndex={0}>
      <table className="result-table">
        <thead>
          <tr><th scope="col">指标</th><th scope="col">{period.currentTitle}</th><th scope="col">{period.priorTitle}</th>
            <th scope="col">变化额</th><th scope="col">变化率</th></tr>
        </thead>
        <tbody>
          {period.metrics.map(metric => {
            const digits = metric.unit === '笔' ? 0 : 2
            return <tr key={metric.key}>
              <th scope="row">{metric.label}<small>（{metric.unit}）</small></th>
              <td>{format(metric.current, digits)}</td>
              <td>{format(metric.comparison, digits)}</td>
              <td>{format(metric.change, digits, true)}</td>
              <td>{metric.change_rate == null
                ? metric.change == null ? '—' : '无可比基数'
                : `${format(metric.change_rate, 2, true)}%`}</td>
            </tr>
          })}
        </tbody>
      </table>
    </div>
  )
}
