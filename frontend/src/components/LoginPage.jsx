import { useState } from 'react'
import Logo from './Logo.jsx'
import CredentialFields from './CredentialFields.jsx'
import { requestAccount } from '../services/api.js'
import { ThemeSelect } from '../theme.jsx'

export default function LoginPage({ onSignIn, publicModel }) {
  const [mode, setMode] = useState({ '/register': 'register', '/reset': 'reset-password' }[window.location.pathname] || 'login')
  const registering = mode === 'register'
  const resetting = mode === 'reset-password'
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [needsCode, setNeedsCode] = useState(false)

  async function submit(event) {
    event.preventDefault()
    if (pending) return
    const form = event.currentTarget
    setPending(true)
    setError('')
    try {
      const user = await requestAccount(mode, Object.fromEntries(new FormData(form)))
      form.reset()
      if (resetting) {
        go('login')
        setError('密码已重置，请使用新密码登录。')
      } else onSignIn(user)
    } catch (err) {
      if (err.code === 'mfa_required') setNeedsCode(true)
      setError(err.message)
    } finally {
      setPending(false)
    }
  }

  function go(next) {
    window.history.replaceState(null, '', next === 'reset-password' ? '/reset' : `/${next}`)
    setMode(next)
    setNeedsCode(false)
    setError('')
  }

  return (
    <main className="login-screen">
      <div className="login-card">
        <div className="login-header">
          <div className="login-brand"><Logo size={36} /> DataPeak</div>
          <ThemeSelect />
        </div>
        <h1>{resetting ? '重置密码' : registering ? '开通账号' : '登录 DataPeak'}</h1>
        <p>{publicModel ? '测试版 · 使用模拟电商数据' : '用自然语言查询经营数据，继续你的分析。'}</p>
        <form key={mode} onSubmit={submit}>
          <fieldset disabled={pending}>
            {resetting ? <>
              <label>重置码<input name="code" required minLength={43} maxLength={43} /></label>
              <label>新密码<input name="password" type="password" autoComplete="new-password" required minLength={12} maxLength={128} /></label>
            </> : <CredentialFields registering={registering} />}
            {mode === 'login' && needsCode && <label>验证器动态码或恢复码
              <input name="mfa_code" type="password" autoComplete="one-time-code" maxLength={22} required autoFocus />
            </label>}
            <button className="primary-action" type="submit">{pending ? '正在提交…' : resetting ? '重置密码' : registering ? '开通并登录' : '登录'}</button>
          </fieldset>
        </form>
        {error && <p className="account-error" role="alert">{error}</p>}
        <button className="text-action" type="button" disabled={pending} onClick={() => go(mode === 'login' ? 'register' : 'login')}>
          {mode === 'login' ? '使用邀请码' : '返回登录'}
        </button>
        {mode === 'login' && <button className="text-action" type="button" disabled={pending} onClick={() => go('reset-password')}>我有重置码</button>}
      </div>
    </main>
  )
}
