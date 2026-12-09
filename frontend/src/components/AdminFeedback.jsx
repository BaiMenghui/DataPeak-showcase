import { feedbackCategories } from './FeedbackForm.jsx'

export const feedbackStatuses = { pending: '待处理', investigating: '处理中', resolved: '已修复' }
const outcomes = { ok: '已返回结果', clarification: '需要澄清', error: '查询失败', rejected: '查询被拒绝', unsupported: '超出范围' }
const scenes = { account_feedback: '账号页反馈', request_failure: '请求失败' }

export default function AdminFeedback({ items, busy, onUpdate, timestamp }) {
  return <ul className="admin-feedback-list">
    {items.map((row) => (
      <li key={row.id} className="admin-feedback">
        <div className="feedback-heading">
          <h4>{feedbackCategories[row.category]}</h4>
          <span className="admin-status" data-active={row.status === 'resolved'}>{feedbackStatuses[row.status]}</span>
        </div>
        <dl className="feedback-metadata">
          <div><dt>提交时间</dt><dd>{timestamp(row.created_at)}</dd></div>
          <div><dt>场景</dt><dd>{scenes[row.scene] || outcomes[row.outcome] || '分析回复'}</dd></div>
          <div><dt>提交版本</dt><dd>{row.release}</dd></div>
          {row.query_release && <div><dt>分析版本</dt><dd>{row.query_release}</dd></div>}
          <div><dt>反馈编号</dt><dd><code>{row.id}</code></dd></div>
          {row.request_id && <div><dt>请求编号</dt><dd><code>{row.request_id}</code></dd></div>}
        </dl>
        <details>
          <summary>查看和处理</summary>
          {row.note && <><h5>用户说明</h5><p className="feedback-text">{row.note}</p></>}
          {row.shared_question && <><h5>用户附带的提问</h5><p className="feedback-text">{row.shared_question}</p></>}
          {row.shared_answer && <><h5>用户附带的回复</h5><p className="feedback-text">{row.shared_answer}</p></>}
          <form className="feedback-form" onSubmit={event => {
            event.preventDefault()
            const form = new FormData(event.currentTarget)
            onUpdate(row.id, {
              status: form.get('status'),
              resolution: form.get('resolution'),
              expected_status: row.status,
              expected_resolution: row.resolution,
            })
          }}>
            <fieldset disabled={busy}>
              <label>处理状态
                <select name="status" defaultValue={row.status}>
                  {Object.entries(feedbackStatuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <label>处理记录（选填）
                <textarea name="resolution" rows={2} maxLength={1000} defaultValue={row.resolution ?? ''} />
              </label>
              <button type="submit">保存处理结果</button>
            </fieldset>
          </form>
        </details>
      </li>
    ))}
  </ul>
}
