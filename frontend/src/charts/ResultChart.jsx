import { useEffect, useRef, useState } from 'react'
import * as echarts from 'echarts'
import { useTheme } from '../theme.jsx'

const PALETTES = {
  light: {
    colors: ['#2864d5', '#168264', '#7954ba', '#a76113'],
    decrease: '#cb475b', label: '#526075', axis: '#a0adc0', split: '#e4eaf2',
    surface: '#ffffff', border: '#c8d3e3', text: '#192232', onSeries: '#ffffff', missing: '#e0e6ef',
  },
  dark: {
    colors: ['#bfd3fb', '#88cabb', '#c6b4e9', '#dfb685'],
    decrease: '#e89ba8', label: '#a5a5af', axis: '#70707c', split: '#24242a',
    surface: '#111115', border: '#373740', text: '#f3f3f6', onSeries: '#10131b', missing: '#24242a',
  },
}
const formatNumber = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

function displayValue(value, unit) {
  return value === null || value === undefined ? '—' : `${formatNumber.format(value)}${unit ? ` ${unit}` : ''}`
}

export default function ResultChart({ chartConfig, type }) {
  const theme = useTheme()
  const element = useRef(null)
  const instance = useRef(null)
  const [selectedView, setSelectedView] = useState(null)
  const kind = type || chartConfig?.chart_type || chartConfig?.type
  const drawsChart = Boolean(chartConfig && kind && !['none', 'metric'].includes(kind))
  const views = chartConfig?.views
  const activeView = views?.find((view) => view.key === selectedView) || views?.[0]
  const unit = activeView?.unit ?? chartConfig?.unit

  useEffect(() => {
    if (!drawsChart) return
    const chart = echarts.init(element.current)
    instance.current = chart
    const resize = new ResizeObserver(() => chart.resize())
    resize.observe(element.current)
    return () => {
      resize.disconnect()
      chart.dispose()
      instance.current = null
    }
  }, [drawsChart])

  useEffect(() => {
    if (!instance.current) return
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const update = () => instance.current?.setOption(
      { ...chartOptions(kind, activeView ? { ...chartConfig, ...activeView } : chartConfig, theme), animation: !motion.matches },
      { replaceMerge: ['xAxis', 'yAxis', 'series', 'grid', 'legend', 'visualMap'] },
    )
    update()
    motion.addEventListener('change', update)
    return () => motion.removeEventListener('change', update)
  }, [kind, chartConfig, drawsChart, activeView, theme])

  if (kind === 'metric' && chartConfig?.metric) {
    return (
      <div className="chart-metric" aria-label={chartConfig.metric.label}>
        <span>{chartConfig.metric.label}</span>
        <strong>{displayValue(chartConfig.metric.value, chartConfig.unit)}</strong>
      </div>
    )
  }
  if (!drawsChart) return null

  let height
  if (kind === 'horizontal_bar') height = Math.max(300, Math.min(900, (chartConfig.labels?.length || 0) * 28 + 56))
  if (kind === 'heatmap') height = Math.max(288, (chartConfig.cohorts?.length || 0) * 36 + 135)
  return (
    <div className="result-chart">
      <div className="chart-heading">
        {chartConfig.title && <div className="chart-title">{chartConfig.title}</div>}
        {unit && <span className="chart-unit" aria-label={`单位 ${unit}`}>{unit}</span>}
      </div>
      {views?.length > 1 && (
        <div className="chart-toolbar" role="group" aria-label="显示指标">
          {views.map((view) => (
            <button
              key={view.key}
              type="button"
              aria-pressed={activeView.key === view.key}
              className={`chart-type-btn ${activeView.key === view.key ? 'active' : ''}`}
              onClick={() => setSelectedView(view.key)}
            >
              {view.label}
            </button>
          ))}
        </div>
      )}
      <div
        ref={element}
        className="result-chart-canvas"
        style={height ? { height } : undefined}
        role="img"
        aria-label={[chartConfig.title || '经营数据图表', activeView?.label, unit].filter(Boolean).join(' · ')}
      />
    </div>
  )
}

function categoryAxis(labels, palette, options = {}) {
  return {
    type: 'category',
    data: labels,
    axisLabel: { color: palette.label, hideOverlap: true, ...options },
    axisLine: { lineStyle: { color: palette.axis } },
    axisTick: { show: false },
  }
}

function valueAxis(unit, palette) {
  return {
    type: 'value',
    name: unit || '',
    nameTextStyle: { color: palette.label },
    axisLabel: { color: palette.label, formatter: (value) => formatNumber.format(value) },
    splitLine: { lineStyle: { color: palette.split } },
  }
}

const GRID = { left: 12, right: 28, top: 45, bottom: 24, containLabel: true }

export function chartOptions(type, spec, theme = 'light') {
  const palette = PALETTES[theme]
  const legend = { type: 'scroll', top: 4, textStyle: { color: palette.label } }
  const tooltip = {
    renderMode: 'richText', confine: true, backgroundColor: palette.surface,
    borderColor: palette.border, textStyle: { color: palette.text },
  }
  const shared = {
    color: palette.colors,
    animationDuration: 300,
    animationEasing: 'cubicOut',
    animationDurationUpdate: 240,
    animationEasingUpdate: 'cubicInOut',
    animationThreshold: 500,
  }
  if (type === 'waterfall') return { ...shared, ...waterfallOptions(spec, palette, tooltip) }
  if (type === 'heatmap') return { ...shared, ...heatmapOptions(spec, palette, tooltip) }
  if (type === 'funnel') return { ...shared, ...funnelOptions(spec, palette, tooltip) }
  const labels = spec.labels || []
  const series = spec.series?.length ? spec.series : [{ name: '数值', data: spec.values || [] }]
  const valueFormatter = (value) => displayValue(value, spec.unit)
  const dataPoints = (entry) => entry.data.map((value, index) => ({ name: labels[index], value }))

  if (type === 'pie') {
    return {
      ...shared,
      tooltip: { ...tooltip, trigger: 'item', valueFormatter },
      legend: { ...legend, top: 'auto', bottom: 8 },
      series: [{
        id: series[0].key || series[0].name || 'metric',
        type: 'pie',
        radius: ['38%', '65%'],
        center: ['50%', '46%'],
        avoidLabelOverlap: true,
        label: { color: palette.label, formatter: '{b}  {d}%' },
        emphasis: { scale: true, scaleSize: 6 },
        universalTransition: true,
        data: dataPoints(series[0]),
      }],
    }
  }

  const horizontal = type === 'horizontal_bar'
  const line = type === 'line'
  const category = categoryAxis(labels, palette, horizontal
    ? { width: 116, overflow: 'truncate' }
    : { width: 96, overflow: 'truncate' })
  if (horizontal) category.inverse = true
  if (line) category.boundaryGap = false
  const value = valueAxis(spec.unit, palette)

  return {
    ...shared,
    grid: series.length > 1 ? { ...GRID, top: 62 } : GRID,
    legend: series.length > 1 ? legend : undefined,
    tooltip: { ...tooltip, trigger: 'axis', axisPointer: { type: line ? 'line' : 'shadow' }, valueFormatter },
    xAxis: horizontal ? { ...value, name: '' } : category,
    yAxis: horizontal ? category : value,
    series: series.map((entry) => ({
      type: line ? 'line' : 'bar',
      id: entry.key || entry.name,
      name: entry.name,
      data: dataPoints(entry),
      universalTransition: true,
      emphasis: { focus: 'series' },
      ...(line
        ? { showSymbol: labels.length < 15, connectNulls: false, lineStyle: { width: 2.5 } }
        : {
            barMaxWidth: horizontal ? 22 : 34,
            itemStyle: { borderRadius: horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0] },
            animationDelay: (index) => Math.min(index * 22, 170),
          }),
    })),
  }
}

function funnelOptions(spec, palette, tooltip) {
  const stages = spec.stages || []
  const values = new Map(stages.map(stage => [stage.name, stage]))
  return {
    tooltip: {
      ...tooltip,
      trigger: 'item',
      formatter: ({ name }) => {
        const stage = values.get(name)
        const lines = [name, `${formatNumber.format(stage.count)} 个会话`]
        if (stage.lost !== null && stage.rate !== null) {
          lines.push(`较上一步转化 ${formatNumber.format(stage.rate)}%`)
          lines.push(`流失 ${formatNumber.format(stage.lost)} 个（${formatNumber.format(stage.drop)}%）`)
        }
        return lines.join('\n')
      },
    },
    series: [{
      id: 'traffic-conversion',
      type: 'funnel',
      sort: 'none',
      left: '10%',
      width: '80%',
      top: 20,
      bottom: 22,
      min: 0,
      max: stages[0]?.count || 1,
      minSize: '0%',
      maxSize: '100%',
      gap: 4,
      label: {
        show: true,
        position: 'inside',
        color: palette.onSeries,
        formatter: ({ name, value }) => value ? `${name}\n${formatNumber.format(value)}` : '',
      },
      itemStyle: { borderColor: palette.surface, borderWidth: 1 },
      emphasis: { itemStyle: { opacity: 0.85 } },
      data: stages.map((stage, index) => ({
        name: stage.name, value: stage.count, itemStyle: { color: palette.colors[index % palette.colors.length] },
      })),
    }],
  }
}

function heatmapOptions(spec, palette, tooltip) {
  const cells = spec.cells || []
  const cohorts = spec.cohorts || []
  const indices = new Map(cohorts.map((cohort, index) => [cohort, index]))
  return {
    grid: { ...GRID, top: 16, bottom: 69 },
    xAxis: categoryAxis(spec.months || [], palette),
    yAxis: { ...categoryAxis(cohorts, palette), inverse: true },
    visualMap: {
      min: 0,
      max: 100,
      dimension: 2,
      orient: 'horizontal',
      left: 'center',
      bottom: 8,
      text: ['100%', '0%'],
      textStyle: { color: palette.label },
      itemWidth: 13,
      itemHeight: 104,
      inRange: { color: ['#243952', '#2462a3', '#147360'] },
      outOfRange: { color: palette.missing },
    },
    tooltip: {
      ...tooltip,
      trigger: 'item',
      formatter: ({ dataIndex }) => {
        const cell = cells[dataIndex]
        const detail = cell.rate === null ? '观察期未满' : `${cell.returned} / ${cell.size} 人再次购买\n留存率 ${displayValue(cell.rate, '%')}`
        return `${cell.cohort} 首购 · 第 ${cell.offset} 月\n${detail}`
      },
    },
    series: [{
      id: 'purchase-retention',
      type: 'heatmap',
      data: cells.map((cell) => ({
        name: `${cell.cohort} M${cell.offset}`,
        value: [cell.offset - 1, indices.get(cell.cohort), cell.rate ?? -1],
      })),
      label: {
        show: true,
        color: '#f2f5fa',
        rich: { missing: { color: palette.text } },
        formatter: ({ dataIndex }) => {
          const rate = cells[dataIndex].rate
          return rate === null ? '{missing|—}' : `${formatNumber.format(rate)}%`
        },
      },
      itemStyle: { borderColor: palette.surface, borderWidth: 2 },
      emphasis: { itemStyle: { borderColor: palette.axis, borderWidth: 1 } },
    }],
  }
}

function waterfallOptions(spec, palette, tooltip) {
  const steps = spec.steps || []
  const fills = { total: palette.colors[0], increase: palette.colors[1], decrease: palette.decrease }
  return {
    grid: GRID,
    xAxis: categoryAxis(steps.map((step) => step.name), palette, { width: 90, overflow: 'truncate' }),
    yAxis: valueAxis(spec.unit, palette),
    tooltip: {
      ...tooltip,
      trigger: 'item',
      formatter: ({ dataIndex }) => {
        const step = steps[dataIndex]
        const sign = step.kind !== 'total' && step.value > 0 ? '+' : ''
        return `${step.name}\n${sign}${displayValue(step.value, spec.unit)}`
      },
    },
    series: [{
      id: 'contribution',
      type: 'custom',
      encode: { x: 0, y: [1, 2] },
      data: steps.map((step, index) => ({ name: step.name, value: [index, step.from, step.to] })),
      renderItem(params, api) {
        const start = api.coord([api.value(0), api.value(1)])
        const end = api.coord([api.value(0), api.value(2)])
        const width = Math.min(44, api.size([1, 0])[0] * 0.56)
        const step = steps[params.dataIndex]
        const bar = {
          type: 'rect',
          shape: { x: start[0] - width / 2, y: Math.min(start[1], end[1]), width, height: Math.max(1, Math.abs(start[1] - end[1])) },
          style: { fill: fills[step.kind] },
          enterFrom: { shape: { y: start[1], height: 0 } },
          transition: ['shape'],
          emphasis: { style: { opacity: 0.78 } },
        }
        if (params.dataIndex === 0) return bar
        const level = step.kind === 'total' ? step.to : step.from
        const previous = api.coord([api.value(0) - 1, level])
        const current = api.coord([api.value(0), level])
        return {
          type: 'group',
          children: [
            {
              type: 'line',
              silent: true,
              shape: { x1: previous[0] + width / 2, y1: previous[1], x2: current[0] - width / 2, y2: current[1] },
              style: { stroke: palette.axis, lineDash: [3, 3] },
            },
            bar,
          ],
        }
      },
    }],
  }
}
