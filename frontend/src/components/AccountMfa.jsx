import { useEffect, useRef, useState } from 'react'
import QRCode from 'qrcode'
import { submitMfa } from '../services/api.js'

function AuthenticatorSetup({ secret, username }) {
  const heading = useRef(null)
  const canvas = useRef(null)
  const [qrState, setQrState] = useState('loading')
  const [copyStatus, setCopyStatus] = useState('')

  useEffect(() => {
    let active = true
    const target = canvas.current
    const params = new URLSearchParams({ secret, issuer: 'DataPeak', algorithm: 'SHA1', digits: '6', period: '30' })
    const uri = `otpauth://totp/DataPeak:${encodeURIComponent(username)}?${params}`
    QRCode.toCanvas(target, uri, { scale: 5 }, (error) => {
      if (active) setQrState(error ? 'error' : 'ready')
    })
    return () => { active = false }
  }, [secret, username])

  useEffect(() => {
    if (qrState === 'loading') return
    heading.current?.focus()
  }, [qrState])

  async function copyKey() {
    try {
      await navigator.clipboard.writeText(secret)
      setCopyStatus('已复制密钥')
    } catch {
      setCopyStatus('无法自动复制，请选中密钥手动复制。')
    }
  }

  return <div className="mfa-setup">
    <h4 ref={heading} tabIndex={-1}>扫描绑定二维码</h4>
    <p>打开手机验证器，选择「扫描二维码」并添加当前 DataPeak 条目。若曾经开始过绑定，请使用这次新添加的条目。</p>
    <canvas ref={canvas} hidden={qrState !== 'ready'} className="mfa-qr"
      role="img" aria-label="DataPeak 验证器绑定二维码" />
    {qrState === 'loading' && <p role="status">正在生成二维码…</p>}
    {qrState === 'error' && <p role="status">二维码暂时不可用，可以手动添加。</p>}
    <details open={qrState === 'error' ? true : undefined}>
      <summary>手动添加或复制密钥</summary>
      <p>在验证器中选择基于时间的验证码（TOTP），添加账号 {username}。</p>
      <code>{secret}</code>
      <button className="text-action" type="button" onClick={copyKey}>复制密钥</button>
      {copyStatus && <span role="status">{copyStatus}</span>}
    </details>
  </div>
}

export default function AccountMfa({ user, onIdentityChange, onInvalidIdentity }) {
  const [secret, setSecret] = useState('')
  const [recovery, setRecovery] = useState([])
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  async function submit(event) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = Object.fromEntries(new FormData(form))
    setPending(true)
    setError('')
    try {
      if (secret) {
        const data = await submitMfa('confirm', fields, user.id)
        setSecret('')
        setRecovery(data.recovery_codes)
        onIdentityChange(data.user)
      } else {
        const data = await submitMfa('setup', fields, user.id)
        form.reset()
        setSecret(data.secret)
      }
    } catch (err) {
      if (err.status === 401) onInvalidIdentity()
      else setError(err.message)
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="account-mfa" aria-label="双重验证">
      <h3>双重验证</h3>
      {!user.mfa_enabled && user.owner_mfa_grace_until * 1000 > Date.now() && (
        <p>所有者临时后台授权至 {new Date(user.owner_mfa_grace_until * 1000).toLocaleString('zh-CN')}。可在此之前绑定验证器。</p>
      )}
      {recovery.length > 0 ? <>
        <p>已绑定验证器。请保存以下恢复码，每个只可使用一次，离开此页后将无法再次查看。</p>
        <ul>{recovery.map(code => <li key={code}><code>{code}</code></li>)}</ul>
        <button type="button" className="text-action" onClick={() => setRecovery([])}>已保存</button>
      </> : user.mfa_enabled ? <p>验证器已绑定。</p> : <>
        <form key={secret ? 'confirm' : 'setup'} onSubmit={submit}>
          <fieldset disabled={pending}>
            {secret ? <>
              <AuthenticatorSetup key={secret} secret={secret} username={user.username} />
              <label>验证器显示的六位动态码<input name="code" inputMode="numeric" pattern="[0-9]{6}"
                autoComplete="one-time-code" maxLength={6} required /></label>
              <p className="mfa-hint">若验证码即将刷新，请等新的动态码出现后再提交。</p>
            </> : <>
              <p>输入 DataPeak 登录密码，点「生成绑定二维码」。通过密码验证后，二维码会显示在这里。</p>
              <label>当前密码<input name="password" type="password" autoComplete="current-password" minLength={12} maxLength={128} required /></label>
            </>}
            <button type="submit" className="primary-action">{pending ? '正在验证…' : secret ? '确认绑定' : '生成绑定二维码'}</button>
            {secret && <button type="button" className="text-action" onClick={() => { setSecret(''); setError('') }}>重新开始</button>}
          </fieldset>
        </form>
        {error && <p className="account-error" role="alert">{error}</p>}
        {error && secret && <p className="mfa-hint">请核对手机开启了自动日期和时间，并使用本次扫码添加的条目。</p>}
      </>}
    </section>
  )
}
