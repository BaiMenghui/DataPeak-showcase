import { useEffect, useState } from 'react'
import ChartPanel from '../charts/ChartPanel.jsx'
import { adminRequest } from '../services/api.js'
import AdminFeedback, { feedbackStatuses } from './AdminFeedback.jsx'
import TestLogs from './TestLogs.jsx'

const roles = { owner: '所有者', operator: '运营管理员', member: '普通用户' }
const kinds = { daily: '日报', weekly: '周报', monthly: '月报', query: '常规查询' }
const states = { ok: '成功', clarification: '需要澄清', error: '执行失败', rejected: '被拒绝' }
const actions = { account_change: '账号变更', invite_issue: '发放邀请码', invite_revoke: '撤销邀请码', password_reset_issue: '发放重置码', feedback_update: '处理反馈', owner_mfa_grace: '临时所有者授权' }
const tabs = { overview: '运营概览', accounts: '账号与权限', invitations: '邀请码', feedback: '用户反馈', 'runtime-logs': '运行日志', 'test-logs': '测试日志', audit: '操作日志' }
const ownerTabs = ['audit', 'test-logs', 'runtime-logs']
const timestamp = (value) => value ? new Date(value * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '—'
const number = new Intl.NumberFormat('zh-CN')

function Table({ headers, children }) {
  return <div className="result-table-wrap admin-table-wrap"><table className="result-table admin-table">
    <thead><tr>{headers.map((head) => <th key={head}>{head}</th>)}</tr></thead>
    <tbody>{children}</tbody>
  </table></div>
}

export default function AdminConsole({ user, onInvalidIdentity }) {
  const [tab, setTab] = useState(() => {
    const initial = new URLSearchParams(window.location.search).get('tab')
    return user.role === 'owner' && ownerTabs.includes(initial) ? initial : 'overview'
  })
  const [days, setDays] = useState(30)
  const [offset, setOffset] = useState(0)
  const [feedbackStatus, setFeedbackStatus] = useState('')
  const [logFilters, setLogFilters] = useState({ username: '', status: '' })
  const [revision, setRevision] = useState(0)
  const [response, setResponse] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [issued, setIssued] = useState(null)

  const pageSize = ['feedback', 'test-logs'].includes(tab) ? 20 : 50
  const params = new URLSearchParams(tab === 'overview' ? { days } : { offset })
  if (tab === 'feedback' && feedbackStatus) params.set('status', feedbackStatus)
  if (tab === 'runtime-logs') {
    if (logFilters.username) params.set('username', logFilters.username)
    if (logFilters.status) params.set('status', logFilters.status)
  }
  const suffix = params.toString()
  const requestPath = `/${tab}?${suffix}`
  const requestKey = `${user.id}:${requestPath}:${revision}`
  // A tab can render before the previous effect's cleanup runs.
  const current = response?.key === requestKey ? response : null
  const data = current?.data

  useEffect(() => {
    const controller = new AbortController()
    adminRequest(requestPath, { signal: controller.signal, accountId: user.id })
      .then((data) => {
        if (!controller.signal.aborted) setResponse({ key: requestKey, data })
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        if (err.status === 401) onInvalidIdentity()
        else setResponse({ key: requestKey, error: err.message })
      })
    return () => controller.abort()
  }, [requestPath, requestKey, onInvalidIdentity, user.id])

  async function mutate(path, method, body) {
    if (busy) return
    setBusy(true)
    setError('')
    setIssued(null)
    try {
      const response = await adminRequest(path, { method, body, accountId: user.id })
      if (response.code) setIssued(response)
      if (path === '/test-logs' && method === 'POST') setOffset(0)
      setRevision((v) => v + 1)
      if (method === 'PATCH' && path === `/accounts/${user.id}`) onInvalidIdentity()
      return true
    } catch (err) {
      if (err.status === 401) onInvalidIdentity()
      else {
        setError(err.message)
        if (err.status === 409 && path.startsWith('/feedback/')) setRevision((v) => v + 1)
      }
      return false
    } finally {
      setBusy(false)
    }
  }

  const dataRows = data?.items ?? []
  const daily = data?.daily ?? []
  const total = daily.reduce((sum, row) => sum + row.queries, 0)
  const successful = daily.reduce((sum, row) => sum + row.succeeded, 0)
  const chart = { chart_type: 'line', title: '每日查询与成功量', unit: '次', labels: daily.map(r => r.date),
    series: [{ key: 'queries', name: '查询量', data: daily.map(r => r.queries) },
      { key: 'success', name: '成功量', data: daily.map(r => r.succeeded) }] }

  return <main className="admin-console">
    <nav className="admin-nav" aria-label="管理后台导航">
      <h2>管理后台</h2>
      {Object.entries(tabs).filter(([key]) => user.role === 'owner' || !ownerTabs.includes(key)).map(([key, label]) =>
        <button key={key} aria-current={tab === key ? 'page' : undefined} onClick={() => {
          setTab(key); setOffset(0); setError(''); setIssued(null)
        }}>{label}</button>)}
    </nav>
    <section className="admin-content" aria-labelledby="admin-section-title" aria-busy={!current}>
      <header className="admin-heading">
        <h3 id="admin-section-title">{tabs[tab]}</h3>
        {tab === 'overview' && <label className="admin-range">统计范围 <select value={days} onChange={e => setDays(Number(e.target.value))}>
          <option value={7}>最近 7 天</option><option value={30}>最近 30 天</option><option value={90}>最近 90 天</option>
        </select></label>}
        {tab === 'invitations' && <button className="primary-action" disabled={busy} onClick={() => mutate('/invitations', 'POST')}>生成邀请码</button>}
        {tab === 'feedback' && <label className="admin-range">处理状态
          <select value={feedbackStatus} onChange={event => {
            setFeedbackStatus(event.target.value)
            setOffset(0)
          }}>
            <option value="">全部状态</option>
            {Object.entries(feedbackStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>}
      </header>
      {tab === 'runtime-logs' && <form className="admin-issued" onSubmit={event => {
        event.preventDefault()
        const values = new FormData(event.currentTarget)
        setLogFilters({ username: values.get('username').trim(), status: values.get('status') })
        setOffset(0)
      }}>
        <label>用户名<input name="username" defaultValue={logFilters.username} placeholder="全部账号"
          maxLength={40} pattern="[A-Za-z0-9_]+" /></label>
        <label>处理状态<select name="status" defaultValue={logFilters.status}>
          <option value="">全部状态</option>
          {Object.entries(states).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <button type="submit">筛选</button>
        <button type="button" onClick={() => setRevision(v => v + 1)}>刷新</button>
      </form>}
      {error && <p role="alert" className="account-error">{error}</p>}
      {current?.error && <div className="admin-feedback" role="alert">
        <p>{current.error}</p>
        <button onClick={() => setRevision(v => v + 1)}>重试</button>
      </div>}
      {issued && <div className="admin-issued" role="status">
        <label>一次性代码<input readOnly value={issued.code} onFocus={e => e.target.select()} /></label>
        <span>有效至 {timestamp(issued.expires_at)}</span>
        <button onClick={() => setIssued(null)}>隐藏代码</button>
      </div>}
      {tab === 'overview' && data && <>
          <dl className="admin-metrics">
            <div><dt>查询量</dt><dd>{number.format(total)} <small>次</small></dd></div>
            <div><dt>成功查询</dt><dd>{number.format(successful)} <small>次</small></dd></div>
            <div><dt>查询成功率</dt><dd>{total ? `${(successful / total * 100).toFixed(1)}%` : '—'}</dd></div>
          </dl>
          {daily.length ? <div className="admin-trend"><ChartPanel chartConfig={chart} type="line" /></div>
            : <p className="admin-feedback">暂无查询记录</p>}
          {daily.length > 0 && <>
            <h4>每日用量</h4>
            <Table headers={['日期（北京时间）', '活跃账号', '查询量', '成功量', '平均查询耗时']}>
              {daily.map(row => <tr key={row.date}><td>{row.date}</td><td>{row.active_accounts}</td><td>{row.queries}</td><td>{row.succeeded}</td><td>{row.avg_ms} ms</td></tr>)}
            </Table>
            <h4>查询类型与结果</h4>
            <Table headers={['类型', '结果', '次数']}>
              {data.categories.map(row => <tr key={`${row.kind}:${row.status}`}><td>{kinds[row.kind]}</td><td>{states[row.status] || row.status}</td><td>{row.count}</td></tr>)}
            </Table>
          </>}
      </>}
      {tab === 'accounts' && dataRows.length > 0 && <Table headers={['用户名', '角色', '状态', '操作']}>
        {dataRows.map(row => {
          const canManage = user.role === 'owner' || row.role === 'member'
          return <tr key={row.id}><td>{row.username}</td><td>{user.role === 'owner'
            ? <select aria-label={`${row.username}的角色`} value={row.role} disabled={busy}
              onChange={e => { if (window.confirm(`将 ${row.username} 改为${roles[e.target.value]}？`)) mutate(`/accounts/${row.id}`, 'PATCH', { role: e.target.value }) }}>
              {Object.entries(roles).map(([role, label]) => <option key={role} value={role}>{label}</option>)}
            </select> : roles[row.role]}</td><td><span className="admin-status" data-active={Boolean(row.enabled)}>{row.enabled ? '启用' : '停用'}</span></td><td>
            {canManage && <div className="admin-row-actions"><button disabled={busy} onClick={() => {
              if (window.confirm(`确认${row.enabled ? '停用' : '恢复'} ${row.username}？`)) mutate(`/accounts/${row.id}`, 'PATCH', { enabled: !row.enabled })
            }}>{row.enabled ? '停用' : '恢复'}</button>
            <button disabled={busy || !row.enabled} onClick={() => mutate(`/accounts/${row.id}/password-reset`, 'POST')}>生成重置码</button></div>}
          </td></tr>
        })}
      </Table>}
      {tab === 'invitations' && dataRows.length > 0 &&
        <Table headers={['类型', '生成时间', '有效至', '状态', '操作']}>
          {dataRows.map(row => {
            const status = row.used_at ? '已用' : row.revoked_at ? '已撤销' : row.expires_at * 1000 <= Date.now() ? '已过期' : '可用'
            return <tr key={row.id}><td>{roles[row.role]}</td><td>{timestamp(row.created_at)}</td><td>{timestamp(row.expires_at)}</td><td><span className="admin-status" data-active={status === '可用'}>{status}</span></td>
              <td>{status === '可用' && <button disabled={busy} onClick={() => {
                if (window.confirm('撤销这枚邀请码？')) mutate(`/invitations/${row.id}`, 'DELETE')
              }}>撤销</button>}</td></tr>
          })}
        </Table>
      }
      {tab === 'audit' && dataRows.length > 0 && <Table headers={['时间', '操作者', '动作', '对象', '变更']}>
        {dataRows.map(row => <tr key={row.id}><td>{timestamp(row.created_at)}</td><td>{row.actor}</td>
          <td>{actions[row.action] || row.action}</td><td>{row.target}</td><td>{row.detail || '—'}</td></tr>)}
      </Table>}
      {tab === 'runtime-logs' && dataRows.length > 0 && <Table headers={['时间（北京时间）', '用户名', '查询类型', '处理状态', '耗时']}>
        {dataRows.map(row => <tr key={row.id}><td>{timestamp(row.created_at)}</td><td>{row.username}</td>
          <td>{kinds[row.kind] || row.kind}</td><td>{states[row.status] || row.status}</td>
          <td>{number.format(row.duration_ms)} ms</td></tr>)}
      </Table>}
      {tab === 'feedback' && dataRows.length > 0 && <AdminFeedback items={dataRows} busy={busy} timestamp={timestamp}
        onUpdate={(id, body) => mutate(`/feedback/${id}`, 'PATCH', body)} />}
      {tab === 'test-logs' && <TestLogs items={dataRows} busy={busy} timestamp={timestamp}
        onCreate={body => mutate('/test-logs', 'POST', body)}
        onUpdate={(id, body) => mutate(`/test-logs/${id}`, 'PATCH', body)} />}
      {!current && <p className="admin-feedback" role="status">正在读取…</p>}
      {data?.items?.length === 0 && <p className="admin-feedback">暂无记录</p>}
      {(offset > 0 || data?.next_offset != null) && <div className="admin-row-actions admin-pagination">
        <button disabled={!offset || busy} onClick={() => setOffset(Math.max(0, offset - pageSize))}>上一页</button>
        <button disabled={data?.next_offset == null || busy} onClick={() => setOffset(data.next_offset)}>下一页</button>
      </div>}
    </section>
  </main>
}
