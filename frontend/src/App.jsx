import { useCallback, useEffect, useRef, useState } from 'react'
import Logo from './components/Logo.jsx'
import AccountPanel from './components/AccountPanel.jsx'
import Workbench from './components/Workbench.jsx'
import AccountPage from './components/AccountPage.jsx'
import LoginPage from './components/LoginPage.jsx'
import AdminConsole from './components/AdminConsole.jsx'
import { health, requestAccount } from './services/api.js'
import { ThemeSelect } from './theme.jsx'

export default function App() {
  const [backendUp, setBackendUp] = useState(null)
  const [backendIncident, setBackendIncident] = useState('')
  const [publicDemo, setPublicDemo] = useState(false)
  const [publicModel, setPublicModel] = useState(false)
  const [accountsEnabled, setAccountsEnabled] = useState(false)
  const [loginRequired, setLoginRequired] = useState(false)
  const [adminMfaRequired, setAdminMfaRequired] = useState(false)
  const [user, setUser] = useState(undefined)
  const [restoreError, setRestoreError] = useState('')
  const [accountBusy, setAccountBusy] = useState(false)
  const [workspaceBusy, setWorkspaceBusy] = useState(false)
  const channel = useRef(null)
  const identityVersion = useRef(0)
  const [workspaceVersion, setWorkspaceVersion] = useState(0)

  useEffect(() => {
    health().then((data) => {
      setPublicDemo(data.public_demo === true)
      setPublicModel(data.public_model_enabled === true)
      setAccountsEnabled(data.accounts_enabled === true)
      setLoginRequired(data.login_required === true)
      setAdminMfaRequired(data.admin_mfa_required === true)
      setBackendUp(data.status === 'ok')
    }).catch((error) => {
      setBackendIncident(error.incidentId || '')
      setBackendUp(false)
    })
  }, [])

  const refreshIdentity = useCallback(async () => {
    const version = ++identityVersion.current
    setUser(undefined)
    setWorkspaceBusy(false)
    setRestoreError('')
    try {
      const current = await requestAccount('me')
      if (version === identityVersion.current) setUser(current)
    } catch {
      if (version === identityVersion.current) setRestoreError('暂时无法读取登录状态')
    }
  }, [])

  useEffect(() => {
    if (!accountsEnabled) return
    if ('BroadcastChannel' in window) {
      const updates = new BroadcastChannel('datapeak-account')
      updates.addEventListener('message', refreshIdentity)
      channel.current = updates
    }
    refreshIdentity()
    return () => {
      identityVersion.current += 1
      channel.current?.close()
      channel.current = null
    }
  }, [accountsEnabled, refreshIdentity])

  function changeIdentity(current) {
    identityVersion.current += 1
    setUser(current)
    setWorkspaceBusy(false)
    setWorkspaceVersion((version) => version + 1)
    channel.current?.postMessage(null)
  }

  const checkingAccount = accountsEnabled && user === undefined
  const path = window.location.pathname

  useEffect(() => {
    if (!loginRequired || user === undefined) return
    if (!user && !['/login', '/register', '/reset'].includes(window.location.pathname)) {
      window.history.replaceState(null, '', '/login')
    } else if (user && !['/app', '/account', '/admin'].includes(window.location.pathname)) {
      window.history.replaceState(null, '', '/app')
    }
  }, [loginRequired, user])

  if (loginRequired && user === null) {
    return <LoginPage onSignIn={changeIdentity} publicModel={publicModel} />
  }
  const canAdmin = user?.role === 'owner' || user?.role === 'operator'
  const ownerGrace = user?.role === 'owner' && user.owner_mfa_grace_until * 1000 > Date.now()
  const needsAdminMfa = canAdmin && adminMfaRequired && !user.mfa_enabled && !ownerGrace
  const inAdmin = loginRequired && path === '/admin'

  return (
    <div className="app">
      <header className="app-header">
        <Logo size={32} />
        <div className="header-title">
          <h1>DataPeak</h1>
          <span className="subtitle">{publicModel ? '测试版 · 模拟电商数据' : publicDemo ? '公开演示 · 模拟电商数据' : '数据之巅 · 智能数据分析 Agent'}</span>
        </div>
        <div className="header-controls">
          <ThemeSelect />
          {accountsEnabled && (
            <AccountPanel user={user} standalone={loginRequired} workspaceBusy={workspaceBusy} onPending={setAccountBusy}
              onIdentityChange={changeIdentity} restoreError={restoreError} retry={refreshIdentity} />
          )}
          {loginRequired && canAdmin && (
            <a className="admin-entry" href={inAdmin ? '/app' : '/admin'}>
              {inAdmin ? '返回工作台' : '管理后台'}
            </a>
          )}
        </div>
      </header>
      {backendUp === false && <p className="connection-alert" role="alert">
        暂时无法连接服务，请刷新页面重试。{backendIncident && <> 故障编号 <code>{backendIncident}</code></>}
      </p>}
      {checkingAccount ? (
        <p className="workspace-notice" role="status">{restoreError || '正在确认登录状态…'}</p>
      ) : loginRequired && user && path === '/account' ? (
        <AccountPage user={user} onInvalidIdentity={refreshIdentity} onIdentityChange={changeIdentity}
          adminMfaRequired={adminMfaRequired} />
      ) : inAdmin && user ? (
        needsAdminMfa ? <p className="workspace-notice" role="status">进入后台前，请先<a href="/account">在账号页绑定验证器</a>。</p>
          : canAdmin ? <AdminConsole key={`${user.id}:${user.role}`} user={user} onInvalidIdentity={refreshIdentity} />
          : <p className="workspace-notice" role="alert">当前账号没有后台权限。<a href="/app">返回工作台</a></p>
      ) : (
        <Workbench key={`${user?.id ?? 'guest'}:${workspaceVersion}`} accountId={user?.id} publicModel={publicModel}
          disabled={accountBusy || backendUp !== true} onBusy={setWorkspaceBusy}
          onInvalidIdentity={refreshIdentity} />
      )}
    </div>
  )
}
