import { Component, lazy, Suspense } from 'react'

const ResultChart = lazy(() => import('./ResultChart.jsx'))

class ChartBoundary extends Component {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  render() {
    if (this.state.failed) {
      return <p className="chart-note" role="status">图表暂时无法显示，可以继续查看结果表。</p>
    }
    return this.props.children
  }
}

export default function ChartPanel(props) {
  return (
    <ChartBoundary>
      <Suspense fallback={<p className="chart-note" role="status">正在加载图表…</p>}>
        <ResultChart {...props} />
      </Suspense>
    </ChartBoundary>
  )
}
