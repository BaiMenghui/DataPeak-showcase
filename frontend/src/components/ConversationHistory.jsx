import { useId, useState } from 'react'

export default function ConversationHistory({ items, activeId, blocked, loading, onNew, onOpen, onRemove, nextOffset, onMore }) {
  const [expanded, setExpanded] = useState(false)
  const contentId = useId()
  return (
    <aside className={`conversation-history${expanded ? ' history-expanded' : ''}`} aria-label="分析历史">
      <div className="history-header">
        <h2>分析历史</h2>
        <button type="button" className="history-toggle" aria-expanded={expanded} aria-controls={contentId}
          onClick={() => setExpanded(!expanded)}>{expanded ? '收起历史' : '展开历史'}</button>
        <button type="button" className="history-new" disabled={blocked} onClick={() => {
          onNew()
          setExpanded(false)
        }}><span aria-hidden="true">+</span> 新建分析</button>
      </div>
      <div className="history-content" id={contentId}>
        {loading && <p role="status">正在读取历史…</p>}
        {!loading && items.length === 0 && <div className="history-empty">
          <span className="history-empty-icon" aria-hidden="true" />
          <p>暂无已保存的分析</p>
        </div>}
        <ul>
          {items.map((item) => (
            <li key={item.id}>
              <button className="history-open" type="button" disabled={blocked}
                aria-current={item.id === activeId ? 'true' : undefined} title={item.title} onClick={() => {
                  onOpen(item.id)
                  setExpanded(false)
                }}>{item.title}</button>
              <button className="history-remove" type="button" disabled={blocked} aria-label={`删除 ${item.title}`}
                onClick={() => onRemove(item)}>删除</button>
            </li>
          ))}
        </ul>
        {nextOffset !== null && <button type="button" className="history-more" disabled={blocked} onClick={onMore}>加载更多会话</button>}
      </div>
    </aside>
  )
}
