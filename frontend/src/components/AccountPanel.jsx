import { useRef, useState } from 'react'
import { requestAccount } from '../services/api.js'
import CredentialFields from './CredentialFields.jsx'

export default function AccountPanel({ user, workspaceBusy, onPending, onIdentityChange, restoreError, retry, standalone }) {
  const [registering, setRegistering] = useState(false)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const dialog = useRef(null)

  async function changeIdentity(action, body) {
    setPending(true)
    onPending(true)
    setError('')
    try {
      const current = await requestAccount(action, body)
      onIdentityChange(current)
      dialog.current.querySelector('form')?.reset()
      dialog.current.close()
    } catch (err) {
      setError(err.message)
      if (action === 'logout') dialog.current.showModal()
    } finally {
      setPending(false)
      onPending(false)
    }
  }

  function submit(event) {
    event.preventDefault()
    changeIdentity(registering ? 'register' : 'login', Object.fromEntries(new FormData(event.currentTarget)))
  }

  function openLogin() {
    setRegistering(false)
    setError('')
    dialog.current.showModal()
  }

  return (
    <div className="account-panel">
      {user && (standalone
        ? <a href="/account" className="account-name" title="账号设置">{user.username}</a>
        : <span className="account-name" title={user.username}>{user.username}</span>)}
      {restoreError ? <button type="button" title={restoreError} onClick={retry}>重试登录状态</button> : (
      <button type="button" disabled={user === undefined || workspaceBusy || pending}
        onClick={user ? () => changeIdentity('logout') : openLogin}>
        {user ? '退出' : '登录'}
      </button>
      )}
      <dialog ref={dialog} className="account-dialog" aria-labelledby="account-heading"
        onCancel={(event) => { if (pending) event.preventDefault() }}
        onClose={() => dialog.current.querySelector('form')?.reset()}>
        <h2 id="account-heading">{user ? '退出账号' : registering ? '邀请开通' : '登录 DataPeak'}</h2>
        {!user && (
          <form onSubmit={submit} key={String(registering)}>
            <CredentialFields registering={registering} />
            <button type="submit" disabled={pending}>{registering ? '开通并登录' : '登录'}</button>
          </form>
        )}
        {error && <p className="account-error" role="alert">{error}</p>}
        <div className="account-actions">
          {!user && <button type="button" disabled={pending} onClick={() => {
            setRegistering(!registering)
            setError('')
          }}>{registering ? '返回登录' : '使用邀请码'}</button>}
          <button type="button" disabled={pending} onClick={() => dialog.current.close()}>关闭</button>
        </div>
      </dialog>
    </div>
  )
}
