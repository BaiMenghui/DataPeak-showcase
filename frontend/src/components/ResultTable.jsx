/**
 * 结果表格组件：展示后端返回的 columns + rows。
 * 空数据、追问、拒绝等非表格状态由父组件处理，这里只渲染有数据的表格。
 */
export default function ResultTable({ columns, columnLabels, rows, comparison }) {
  if (!columns || columns.length === 0 || !rows || rows.length === 0) return null

  if (comparison?.length) {
    ({ columns, columnLabels, rows } = prepareComparison(columns, columnLabels, rows, comparison))
  }

  return (
    <div className="result-table-wrap">
      <table className="result-table">
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col}>{columnLabels?.[col] || col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j}>{formatCell(cell)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function prepareComparison(columns, columnLabels, rows, comparison) {
  const details = comparison.map((metric, index) => ({
    ...metric,
    currentIndex: columns.indexOf(metric.current_column),
    priorIndex: columns.indexOf(metric.comparison_column),
    changeKey: `comparison-change-${index}`,
    rateKey: `comparison-rate-${index}`,
  }))
  const labels = { ...columnLabels }
  for (const item of details) {
    const prefix = details.length === 1 ? '' : `${item.label ?? item.current_column.replace(/_current$/, '')} `
    labels[item.changeKey] = `${prefix}变化额`
    labels[item.rateKey] = `${prefix}变化率`
  }
  return {
    columns: [...columns, ...details.flatMap((item) => [item.changeKey, item.rateKey])],
    columnLabels: labels,
    rows: rows.map((row, i) => {
      const values = [...row]
      const changes = details.flatMap((item) => {
        const pair = item.rows[i]
        values[item.currentIndex] ??= pair.current
        values[item.priorIndex] ??= pair.comparison
        const rate = pair.change_rate === null
          ? (pair.change === null ? '—' : '无可比基数')
          : `${pair.change_rate}%`
        return [pair.change, rate]
      })
      return [...values, ...changes]
    }),
  }
}

function formatCell(value) {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'number') {
    // 保留两位小数（如果是浮点），整数则直接显示
    return Number.isInteger(value) ? value : value.toFixed(2)
  }
  return String(value)
}
