// Same-origin clients for anonymous queries and the invited account workspace.
async function request(path, { method = 'GET', body, accountId, signal } = {}) {
  const headers = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (accountId) headers['X-DataPeak-Account'] = accountId
  const response = await fetch(path, {
    method, headers, signal, ...(body !== undefined && { body: JSON.stringify(body) }),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    const detail = data?.detail?.message ?? data?.detail
    const message = typeof detail === 'string' ? detail : '请求失败，请重试'
    const id = response.headers.get('X-Request-ID')
    const incidentId = /^[a-f0-9]{32}$/.test(id ?? '') ? id : ''
    throw Object.assign(new Error(incidentId ? `${message}（故障编号 ${incidentId}）` : message), {
      status: response.status,
      incidentId,
      code: data?.detail?.code,
    })
  }
  return response.status === 204 ? null : response.json()
}

export function query(question, sessionId = '', signal) {
  return request('/query', { method: 'POST', body: { question, session_id: sessionId }, signal })
}

export function health() {
  return request('/health')
}

export async function requestAccount(action, body) {
  const data = await request(`/api/auth/${action}`, { method: action === 'me' ? 'GET' : 'POST', body })
  return data.user
}

export function submitMfa(action, body, accountId) {
  return request(`/api/auth/mfa/${action}`, { method: 'POST', body, accountId })
}

export function adminRequest(path, options) {
  return request(`/api/admin${path}`, options)
}

export function submitFeedback(accountId, body) {
  return request('/api/feedback', { method: 'POST', body, accountId })
}

const CONVERSATIONS = '/api/conversations'

export function listConversations(accountId, offset, signal) {
  return request(`${CONVERSATIONS}?offset=${offset}`, { accountId, signal })
}

export function getConversation(accountId, id, before, signal) {
  const cursor = before === null ? '' : `?before=${before}`
  return request(`${CONVERSATIONS}/${encodeURIComponent(id)}${cursor}`, { accountId, signal })
}

export function createConversation(accountId, title, signal) {
  return request(CONVERSATIONS, { method: 'POST', body: { title }, accountId, signal })
}

export function queryConversation(accountId, id, question, signal) {
  return request(`${CONVERSATIONS}/${encodeURIComponent(id)}/query`, {
    method: 'POST', body: { question }, accountId, signal,
  })
}

export function deleteConversation(accountId, id, signal) {
  return request(`${CONVERSATIONS}/${encodeURIComponent(id)}`, { method: 'DELETE', accountId, signal })
}
