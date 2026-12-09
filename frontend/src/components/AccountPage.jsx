import FeedbackForm from './FeedbackForm.jsx'
import AccountMfa from './AccountMfa.jsx'

const ROLE_NAMES = { owner: '所有者', operator: '运营管理员', member: '普通用户' }

export default function AccountPage({ user, onInvalidIdentity, onIdentityChange, adminMfaRequired }) {
  return (
    <main className="account-page">
      <h2>账号</h2>
      <dl>
        <div><dt>用户名</dt><dd>{user.username}</dd></div>
        <div><dt>角色</dt><dd>{ROLE_NAMES[user.role] || ROLE_NAMES.member}</dd></div>
      </dl>
      {adminMfaRequired && ['owner', 'operator'].includes(user.role) && (
        <AccountMfa key={user.id} user={user} onIdentityChange={onIdentityChange} onInvalidIdentity={onInvalidIdentity} />
      )}
      <FeedbackForm key={user.id} accountId={user.id} onInvalidIdentity={onInvalidIdentity} fromAccount />
      <nav className="account-page-links" aria-label="账号快捷入口">
        {user.role === 'owner' && <a href="/admin?tab=test-logs">测试日志</a>}
        <a href="/app">返回分析工作台</a>
      </nav>
    </main>
  )
}
