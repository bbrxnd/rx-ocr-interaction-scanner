import { useState } from 'react'
import type { SubmitEvent } from 'react'
import RecoveryCode from '../components/RecoveryCode'
import { profileRequest, USERNAME_PATTERN } from '../lib/profiles'

type Props = { onBack: () => void; onReset: () => void }

export default function PasswordReset({ onBack, onReset }: Props) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function resetPassword(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const password = form.get('new_password')
    if (password !== form.get('confirm_password')) {
      setError('Your new passwords don’t match.')
      return
    }
    setBusy(true)
    setError('')
    try {
      await profileRequest<void>('/auth/reset-password', 'Resetting your password', {
        method: 'POST',
        body: JSON.stringify({
          username: String(form.get('username')).trim(),
          recovery_code: form.get('recovery_code'),
          new_password: password,
          new_recovery_code: form.get('new_recovery_code'),
          recovery_saved: form.get('recovery_saved') === 'on',
        }),
      })
      onReset()
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not reset your password.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="container page-main">
      <div className="hero">
        <h1 id="page-title" tabIndex={-1}>Reset password</h1>
        <p className="lede">Use your username and the recovery code you saved.</p>
      </div>
      <form className="panel profile-form" onSubmit={(event) => void resetPassword(event)}>
        <fieldset className="profile-fields" disabled={busy}>
          <label className="field-label" htmlFor="reset-username">Username</label>
          <input id="reset-username" name="username" className="text-input" autoComplete="username"
            pattern={USERNAME_PATTERN} minLength={3} maxLength={40} required />
          <label className="field-label" htmlFor="reset-code">Current recovery code</label>
          <input id="reset-code" name="recovery_code" className="text-input" type="password"
            autoComplete="off" maxLength={80} required />
          <label className="field-label" htmlFor="reset-password">New password</label>
          <input id="reset-password" name="new_password" className="text-input" type="password"
            autoComplete="new-password" minLength={8} maxLength={128} required />
          <label className="field-label" htmlFor="reset-confirm">Confirm new password</label>
          <input id="reset-confirm" name="confirm_password" className="text-input" type="password"
            autoComplete="new-password" minLength={8} maxLength={128} required />
          <RecoveryCode />
          <p className="hint">After a successful reset, use this new code for future resets.</p>
          {error && <p className="status error" role="alert">{error}</p>}
          <div className="profile-actions">
            <button type="submit" className="button primary">{busy ? 'Resetting…' : 'Reset password'}</button>
            <button type="button" className="link-button" onClick={onBack}>Back to login</button>
          </div>
        </fieldset>
      </form>
    </main>
  )
}
