export default function CredentialFields({ registering }) {
  return (
    <>
      <label>用户名
        <input name="username" autoComplete="username" required minLength={3} maxLength={40} pattern="[A-Za-z0-9_]+" />
      </label>
      <label>密码
        <input name="password" type="password" autoComplete={registering ? 'new-password' : 'current-password'}
          required minLength={12} maxLength={128} />
      </label>
      {registering && <label>邀请码<input name="invitation" autoComplete="off" required minLength={43} maxLength={43} /></label>}
    </>
  )
}
