import { useState } from 'react'
import type { SubmitEvent } from 'react'
import PersonNameFields from '../components/PersonNameFields'
import RecoveryCode from '../components/RecoveryCode'
import { profileRequest, USERNAME_PATTERN } from '../lib/profiles'
import type { Caretaker } from '../lib/profiles'
import PasswordReset from './PasswordReset'

type Props = { onLogin: (caretaker: Caretaker) => void }

export default function CaretakerLogin({ onLogin }: Props) {
  const [registering, setRegistering] = useState(false)
  const [recovering, setRecovering] = useState(false)
  const [resetComplete, setResetComplete] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const action = registering ? 'Register' : 'Log in'

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const credentials = { username: String(form.get('username')).trim(), password: form.get('password') }
    const names = { first_name: String(form.get('first_name') ?? '').trim(), last_name: String(form.get('last_name') ?? '').trim() }
    const recovery = { new_recovery_code: form.get('new_recovery_code'), recovery_saved: form.get('recovery_saved') === 'on' }
    if (registering && (!names.first_name || !names.last_name)) {
      setError('Enter your first and last name.')
      return
    }
    setError('')
    setBusy(true)
    try {
      const caretaker = await profileRequest<Caretaker>(registering ? '/auth/register' : '/auth/login', action, {
        method: 'POST',
        body: JSON.stringify(registering ? { ...credentials, ...names, ...recovery } : credentials),
      })
      onLogin(caretaker)
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }

  if (recovering) {
    return <PasswordReset onBack={() => setRecovering(false)} onReset={() => {
      setRecovering(false)
      setResetComplete(true)
    }} />
  }

  return (
    <main className="container page-main">
      <div className="hero">
        <h1 id="page-title" tabIndex={-1}>Caretaker {registering ? 'registration' : 'login'}</h1>
        <p className="lede">Keep a separate medication list for each person you care for.</p>
      </div>
      <form className="panel profile-form" onSubmit={(event) => void submit(event)}>
        <fieldset className="profile-fields" disabled={busy}>
          {registering && <PersonNameFields idPrefix="register" />}
          <label className="field-label" htmlFor="username">Username</label>
          <input id="username" name="username" className="text-input" autoComplete="username" required
            minLength={3} maxLength={40} pattern={USERNAME_PATTERN} aria-describedby={registering ? 'username-hint' : undefined} />
          {registering && <p className="hint" id="username-hint">Use 3–40 letters, numbers, dots, underscores or hyphens.</p>}
          <label className="field-label" htmlFor="password">Password</label>
          <input id="password" key={action} name="password" className="text-input" type="password"
            autoComplete={registering ? 'new-password' : 'current-password'} required minLength={8} maxLength={128}
            aria-describedby={registering ? 'password-hint' : undefined} />
          {registering && <p className="hint" id="password-hint">Use at least 8 characters.</p>}
          {registering && <RecoveryCode />}
          {resetComplete && <p className="hint" role="status">Password reset. Log in with your new password.</p>}
          {error && <p className="status error" role="alert">{error}</p>}
          <div className="profile-actions">
            <button type="submit" className="button primary">{busy ? 'Please wait…' : action}</button>
            <button type="button" className="link-button" onClick={() => {
              setRegistering(!registering)
              setError('')
              setResetComplete(false)
            }}>
              {registering ? 'Back to login' : 'Register as a caretaker'}
            </button>
            {!registering && <button type="button" className="link-button" onClick={() => {
              setError('')
              setResetComplete(false)
              setRecovering(true)
            }}>Forgot password?</button>}
          </div>
        </fieldset>
      </form>
    </main>
  )
}
