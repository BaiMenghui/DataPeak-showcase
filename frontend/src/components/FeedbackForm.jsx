import { useRef, useState } from 'react'
import { submitFeedback } from '../services/api.js'

export const feedbackCategories = {
  wrong_result: '结果有误',
  misunderstood: '没理解我的问题',
  slow: '等待太久',
  interface: '界面与图表问题',
  suggestion: '其他建议',
}

export default function FeedbackForm({ accountId, turnId, incidentId, question, onInvalidIdentity, fromAccount = false }) {
  const [busy, setBusy] = useState(false)
  const [receipt, setReceipt] = useState(null)
  const [error, setError] = useState('')
  const submissionId = useRef(null)

  async function submit(event) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const includeContent = form.has('include')
    submissionId.current ??= crypto.randomUUID()
    setBusy(true)
    setError('')
    try {
      setReceipt(await submitFeedback(accountId, {
        id: submissionId.current,
        source: fromAccount ? 'account' : 'analysis',
        category: form.get('category'),
        note: form.get('note'),
        turn_id: turnId ?? null,
        incident_id: incidentId || null,
        include_content: includeContent,
        failed_question: includeContent && !turnId ? question : null,
      }))
    } catch (err) {
      if (err.status === 401) onInvalidIdentity()
      else {
        if (err.status === 409) submissionId.current = null
        setError(err.message)
      }
    } finally {
      setBusy(false)
    }
  }

  if (receipt) return <div>
    <p className="feedback-receipt" role="status">反馈已提交，编号 <code>{receipt.id}</code></p>
    {fromAccount && <button type="button" className="text-action" onClick={() => {
      submissionId.current = null
      setReceipt(null)
    }}>再提交一条</button>}
  </div>

  return <details className="feedback-form">
    <summary>{fromAccount ? '用户反馈' : '反馈问题'}</summary>
    <form onSubmit={submit}>
      <fieldset disabled={busy}>
        <label>问题类型
          <select name="category" required defaultValue="">
            <option value="" disabled>选择问题类型</option>
            {Object.entries(feedbackCategories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>补充说明（选填）
          <textarea name="note" rows={2} maxLength={1000} />
        </label>
        {(turnId || question) && <label className="feedback-consent">
          <input type="checkbox" name="include" />
          {turnId ? '附上本轮提问和回复正文（不附结果表）' : '附上本轮提问'}
        </label>}
        <button type="submit" className="primary-action">
          {busy ? '提交中…' : '提交反馈'}
        </button>
      </fieldset>
      {error && <p role="alert" className="account-error">{error}</p>}
    </form>
  </details>
}
