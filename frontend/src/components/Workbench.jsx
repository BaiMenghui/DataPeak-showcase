import { useEffect, useRef, useState } from 'react'
import Logo from './Logo.jsx'
import Message from './Message.jsx'
import ConversationHistory from './ConversationHistory.jsx'
import {
  createConversation, deleteConversation, getConversation, listConversations, query, queryConversation,
} from '../services/api.js'

const REPORT_SUGGESTIONS = [
  '昨天的数据汇报',
  '本周经营汇报',
  '本月经营汇报',
]

const BUSINESS_SUGGESTIONS = [
  '本月GMV下降主要来自哪些渠道？',
  '本月各渠道的新客和老客分别有多少人，贡献了多少支付金额？',
  '上月从访问到支付的转化率是多少？哪一步流失最多？',
  '上月各渠道的获客成本和广告投入产出比是多少？',
  '过去30天，华东仓缺货天数最多的5个商品是什么？',
  '最近30天各渠道的48小时按时发货率是多少？',
]

const METRIC_HELP = 'GMV怎么算？'

function displayMessage(question, response, id) {
  return {
    ...response, id, question, businessInsight: response.business_insight, metricHelp: response.metric_help,
  }
}

function displayTurn(turn) {
  return displayMessage(turn.question, turn.response, turn.id)
}

export default function Workbench({ accountId, disabled, onBusy, onInvalidIdentity, publicModel }) {
  const [conversations, setConversations] = useState([])
  const [nextOffset, setNextOffset] = useState(null)
  const [historyLoading, setHistoryLoading] = useState(Boolean(accountId))
  const [active, setActive] = useState(null)
  const [nextBefore, setNextBefore] = useState(null)
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const sessionId = useRef()
  const operation = useRef(null)
  const bottom = useRef(null)
  const followBottom = useRef(true)
  const blocked = disabled || busy || historyLoading

  useEffect(() => {
    if (!accountId) return
    const controller = new AbortController()
    listConversations(accountId, 0, controller.signal).then((page) => {
      if (controller.signal.aborted) return
      setConversations(page.items)
      setNextOffset(page.next_offset)
    }).catch((err) => {
      if (controller.signal.aborted) return
      if (err.status === 401) onInvalidIdentity()
      else setError(err.message)
    }).finally(() => { if (!controller.signal.aborted) setHistoryLoading(false) })
    return () => controller.abort()
  }, [accountId, onInvalidIdentity])

  useEffect(() => () => operation.current?.abort(), [])
  useEffect(() => {
    if (followBottom.current) {
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      bottom.current?.scrollIntoView({ behavior: reduced ? 'instant' : 'smooth' })
    }
  }, [messages])

  async function run(action) {
    if (blocked || operation.current) return
    const controller = new AbortController()
    const { signal } = controller
    operation.current = controller
    setBusy(true)
    onBusy(true)
    setError('')
    try {
      await action(signal)
    } catch (err) {
      if (signal.aborted) return
      if (err.status === 401 && accountId) onInvalidIdentity()
      else setError(err.message)
    } finally {
      operation.current = null
      if (!signal.aborted) {
        setBusy(false)
        onBusy(false)
      }
    }
  }

  async function refreshList(signal, offset = 0) {
    const page = await listConversations(accountId, offset, signal)
    if (signal.aborted) return
    setConversations((items) => offset === 0 ? page.items : [
      ...items, ...page.items.filter((row) => !items.some((item) => item.id === row.id)),
    ])
    setNextOffset(page.next_offset)
  }

  function startDraft() {
    setActive(null)
    setNextBefore(null)
    setMessages([])
    setInput('')
    setError('')
  }

  function openConversation(id) {
    run(async (signal) => {
      const saved = await getConversation(accountId, id, null, signal)
      if (signal.aborted) return
      followBottom.current = true
      setActive(saved)
      setMessages(saved.messages.map(displayTurn))
      setNextBefore(saved.next_before)
      setInput('')
    })
  }

  function loadOlder() {
    run(async (signal) => {
      const saved = await getConversation(accountId, active.id, nextBefore, signal)
      if (signal.aborted) return
      followBottom.current = false
      setMessages((items) => [...saved.messages.map(displayTurn), ...items])
      setNextBefore(saved.next_before)
    })
  }

  function removeConversation(conversation) {
    if (!window.confirm(`删除「${conversation.title}」及其中的消息？`)) return
    run(async (signal) => {
      await deleteConversation(accountId, conversation.id, signal)
      if (signal.aborted) return
      if (active?.id === conversation.id) startDraft()
      setConversations((items) => items.filter((item) => item.id !== conversation.id))
      await refreshList(signal)
    })
  }

  function sendQuestion(question) {
    const text = question.trim()
    if (!text) return
    run(async (signal) => {
      setInput('')
      followBottom.current = true
      const pending = { id: `pending-${Date.now()}`, question: text, loading: true }
      setMessages((items) => [...items, pending])
      let completed
      try {
        if (accountId) {
          let conversation = active
          if (!conversation) {
            const title = Array.from(text).slice(0, 80).join('')
            conversation = await createConversation(accountId, title, signal)
            if (signal.aborted) return
            setActive(conversation)
            setConversations((items) => [conversation, ...items])
          }
          completed = displayTurn(await queryConversation(accountId, conversation.id, text, signal))
        } else {
          sessionId.current ??= `web-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
          completed = displayMessage(text, await query(text, sessionId.current, signal), pending.id)
        }
      } catch (err) {
        if (signal.aborted) return
        setInput(text)
        const retryable = err.status == null || err.status === 409 || err.status === 429 || err.status >= 500
        setMessages((items) => items.map((item) => item === pending
          ? { id: pending.id, question: text, error: err.message, incident_id: err.incidentId, retryable } : item))
        if (err.status === 401 && accountId) throw err
        return
      }
      if (signal.aborted) return
      setMessages((items) => items.map((item) => item === pending ? completed : item))
      if (accountId) await refreshList(signal)
    })
  }

  function submit(event) {
    event.preventDefault()
    sendQuestion(input)
  }

  function handleComposerKey(event) {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return
    event.preventDefault()
    sendQuestion(input)
  }

  const hasMessages = messages.length > 0
  const suggestionButton = (question, className = 'suggestion') => (
    <button key={question} type="button" className={className} disabled={blocked}
      onClick={() => sendQuestion(question)}>{question}</button>
  )
  const composer = (
    <form className={hasMessages || accountId ? 'input-bar' : 'hero-form'} onSubmit={submit}>
      <div className="composer-field">
        <textarea rows={1} value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={handleComposerKey}
          placeholder={hasMessages ? '继续提问…' : '输入你的业务问题…'}
          aria-label="分析问题" aria-describedby={publicModel ? 'model-notice' : undefined}
          maxLength={500} disabled={blocked} />
        <button type="submit" disabled={blocked || !input.trim()}>{busy ? '处理中…' : '发送'}</button>
      </div>
      {publicModel && <p id="model-notice" className="composer-notice">部分问题由模型服务处理，请勿输入敏感信息。</p>}
    </form>
  )

  return (
    <div className={`workspace${accountId ? ' workspace-saved' : ''}`}>
      {accountId && <ConversationHistory items={conversations} activeId={active?.id} blocked={blocked}
        loading={historyLoading} onNew={startDraft} onOpen={openConversation} onRemove={removeConversation}
        nextOffset={nextOffset} onMore={() => run((signal) => refreshList(signal, nextOffset))} />}
      <div className="workspace-content">
        {error && <p className="workspace-notice account-error" role="alert">{error}</p>}
        {hasMessages ? (
          <>
            <main className="chat-area" aria-label="分析对话">
              {nextBefore !== null && <button type="button" className="history-more" disabled={blocked} onClick={loadOlder}>
                加载更早消息
              </button>}
              {messages.map((message, index) => <Message key={message.id} msg={message} accountId={accountId}
                onQuickReply={sendQuestion} onInvalidIdentity={onInvalidIdentity}
                onClarification={index === messages.length - 1 ? sendQuestion : undefined}
                onRetry={index === messages.length - 1 ? () => sendQuestion(message.question) : undefined}
                retryDisabled={blocked} />)}
              <div ref={bottom} />
            </main>
          </>
        ) : (
          <main className="hero">
            <div className="hero-inner">
              <div className="hero-brand">
                <Logo size={68} />
                <h2>{active?.title ?? 'DataPeak'}</h2>
                <p className="slogan">用自然语言探索你的经营数据</p>
              </div>
              {!accountId && composer}
              <div className="hero-suggestions">
                <div className="suggestion-reports" role="group" aria-label="经营汇报">
                  {REPORT_SUGGESTIONS.map(question => suggestionButton(question))}
                </div>
                <div className="suggestion-questions" role="group" aria-label="业务分析示例">
                  {BUSINESS_SUGGESTIONS.map(question => suggestionButton(question))}
                </div>
                {suggestionButton(METRIC_HELP, 'suggestion suggestion-help')}
              </div>
            </div>
          </main>
        )}
        {(accountId || hasMessages) && composer}
      </div>
    </div>
  )
}
