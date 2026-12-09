import MetricHelp from './MetricHelp.jsx'
import QueryReport from './QueryReport.jsx'
import FeedbackForm from './FeedbackForm.jsx'

/**
 * 单条对话消息：展示用户问题 + Agent 响应。
 * 根据状态区分：加载中、追问、拒绝、错误、成功（表格+图表+分析）。
 */
export default function Message({ msg, accountId, onQuickReply, onClarification, onRetry, retryDisabled, onInvalidIdentity }) {
  const retryable = msg.retryable || msg.status === 'error' ||
    (msg.status === 'clarification' && Boolean(msg.incident_id))

  return (
    <div className="message">
      <div className="msg-user">
        <div className="bubble bubble-user">{msg.question}</div>
      </div>

      <div className="msg-ai">
        <div className="bubble bubble-ai">
          {msg.loading && (
            <div className="loading">
              <span className="loading-dot" />
              <span className="loading-dot" />
              <span className="loading-dot" />
            </div>
          )}

          {!msg.loading && msg.error && (
            <div className="state-error">⚠️ {msg.error}</div>
          )}

          {!msg.loading && !msg.error && msg.status === 'clarification' && (
            <div className="clarify-card">
              <div className="clarify-head">
                <span className="clarify-icon">💡</span>
                <span className="clarify-title">{msg.answer}</span>
              </div>
              {onClarification && !msg.incident_id && msg.clarification_options?.length > 0 && (
                <div className="clarify-actions" role="group" aria-label="可选的分析条件">
                  {msg.clarification_options.map((option) => (
                    <button key={option} type="button" className="clarify-btn" disabled={retryDisabled}
                      onClick={() => onClarification(option)}>{option}</button>
                  ))}
                </div>
              )}
            </div>
          )}

          {!msg.loading && !msg.error && msg.status === 'rejected' && (
            <div className="state-reject">🔒 {msg.answer || msg.rejection_reason}</div>
          )}

          {!msg.loading && !msg.error && msg.status === 'error' && (
            <div className="state-error">{msg.answer}</div>
          )}

          {!msg.loading && !msg.error && msg.status === 'ok' && (
            msg.metricHelp?.title
              ? <MetricHelp help={msg.metricHelp} onTry={onQuickReply} />
              : <QueryReport msg={msg} />
          )}

          {!msg.error && msg.incident_id && <p className="incident-id">故障编号 <code>{msg.incident_id}</code></p>}

          {onRetry && retryable && <button type="button" className="clarify-btn"
            disabled={retryDisabled} onClick={onRetry}>重试本次查询</button>}

          {accountId && !msg.loading && <FeedbackForm accountId={accountId}
            turnId={Number.isInteger(msg.id) ? msg.id : null} incidentId={msg.incident_id}
            question={msg.question} onInvalidIdentity={onInvalidIdentity} />}

          {msg.sql && (
            <details className="sql-detail">
              <summary>查看 SQL</summary>
              <pre className="sql-code">{msg.sql}</pre>
            </details>
          )}
        </div>
      </div>
    </div>
  )
}
