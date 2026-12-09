import { useRef, useState } from 'react'

function Fields({ title = '', content = '' }) {
  return <>
    <label>问题标题<input name="title" required maxLength={120} defaultValue={title} /></label>
    <label>问题记录<textarea name="content" required maxLength={3000} rows={5} defaultValue={content} /></label>
  </>
}

export default function TestLogs({ items, busy, onCreate, onUpdate, timestamp }) {
  const creationId = useRef(null)
  const inFlight = useRef(false)
  const [notice, setNotice] = useState('')

  async function create(event) {
    event.preventDefault()
    if (inFlight.current || busy) return
    const form = event.currentTarget
    creationId.current ??= crypto.randomUUID()
    inFlight.current = true
    setNotice('')
    try {
      if (await onCreate({ id: creationId.current, ...Object.fromEntries(new FormData(form)) })) {
        creationId.current = null
        form.reset()
        setNotice('测试日志已保存')
      }
    } finally {
      inFlight.current = false
    }
  }

  return <div className="test-logs">
    <form className="feedback-form test-log-create" aria-label="新增测试日志" onSubmit={create}>
      <fieldset disabled={busy}>
        <Fields />
        <button type="submit" className="primary-action">保存测试日志</button>
      </fieldset>
    </form>
    {notice && <p className="feedback-receipt" role="status">{notice}</p>}
    <ul className="admin-feedback-list">
      {items.map(row => (
        <li className="admin-feedback test-log-entry" key={row.id}>
          <h4>{row.title}</h4>
          <p className="test-log-time">创建于 {timestamp(row.created_at)}
            {row.revision > 1 && <> · 更新于 {timestamp(row.updated_at)}</>}
          </p>
          <p className="feedback-text">{row.content}</p>
          <details key={row.revision}>
            <summary>编辑日志</summary>
            <form className="feedback-form" onSubmit={event => {
              event.preventDefault()
              onUpdate(row.id, { revision: row.revision, ...Object.fromEntries(new FormData(event.currentTarget)) })
            }}>
              <fieldset disabled={busy}>
                <Fields title={row.title} content={row.content} />
                <button type="submit">保存修改</button>
              </fieldset>
            </form>
          </details>
        </li>
      ))}
    </ul>
  </div>
}
