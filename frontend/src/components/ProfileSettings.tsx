import { useRef, useState } from 'react'
import type { SubmitEvent } from 'react'
import { ProfileRequestError, profileRequest, USERNAME_PATTERN } from '../lib/profiles'
import type { Caretaker } from '../lib/profiles'
import PersonNameFields from './PersonNameFields'
import RecoveryCode from './RecoveryCode'

type Props = {
  caretaker: Caretaker
  onProfileChanged: (caretaker: Caretaker) => void
  onSignedOut: () => void
}

type View = 'settings' | 'edit' | 'recovery' | 'delete'

const titles: Record<View, string> = {
  settings: 'Profile settings',
  edit: 'Edit profile',
  recovery: 'Recovery code',
  delete: 'Delete your caretaker account?',
}

export default function ProfileSettings({ caretaker, onProfileChanged, onSignedOut }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [view, setView] = useState<View>('settings')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const displayName = [caretaker.first_name, caretaker.last_name].filter(Boolean).join(' ')

  function showView(next: View) {
    setView(next)
    setError('')
    setMessage('')
  }

  function openSettings() {
    showView('settings')
    dialog.current?.showModal()
  }

  async function run(action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await action()
    } catch (error) {
      if (error instanceof ProfileRequestError && error.status === 401) onSignedOut()
      else setError(error instanceof Error ? error.message : 'Could not update your account.')
    } finally {
      setBusy(false)
    }
  }

  function saveProfile(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const profile = {
      first_name: String(form.get('first_name') ?? '').trim(),
      last_name: String(form.get('last_name') ?? '').trim(),
      username: String(form.get('username') ?? '').trim(),
    }
    if (!profile.first_name || !profile.last_name) {
      setError('Enter your first and last name.')
      return
    }
    void run(async () => {
      const updated = await profileRequest<Caretaker>('/auth/account', 'Saving the profile', {
        method: 'PATCH', body: JSON.stringify(profile),
      })
      onProfileChanged(updated)
      setView('settings')
      setMessage('Profile updated.')
    })
  }

  function confirmDeletion(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const password = new FormData(event.currentTarget).get('password')
    void run(async () => {
      await profileRequest<void>('/auth/account', 'Deleting the caretaker account', {
        method: 'DELETE', body: JSON.stringify({ password, confirmed: true }),
      })
      onSignedOut()
    })
  }

  function saveRecoveryCode(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void run(async () => {
      await profileRequest<void>('/auth/recovery-code', 'Saving the recovery code', {
        method: 'PUT',
        body: JSON.stringify({
          password: form.get('password'),
          new_recovery_code: form.get('new_recovery_code'),
          recovery_saved: form.get('recovery_saved') === 'on',
        }),
      })
      setView('settings')
      setMessage('Recovery code saved.')
    })
  }

  function logout() {
    void run(async () => {
      await profileRequest<void>('/auth/logout', 'Logging out', { method: 'POST' })
      onSignedOut()
    })
  }

  return (
    <>
      <button type="button" className="header-link profile-avatar" aria-haspopup="dialog" title="Profile settings"
        aria-label={`Profile settings for ${caretaker.username}`} onClick={openSettings}>
        <span className="profile-avatar-icon" aria-hidden="true" />
      </button>
      <dialog ref={dialog} className="profile-dialog" aria-labelledby="profile-settings-title"
        aria-describedby={view === 'delete' ? 'delete-account-description' : undefined}
        onCancel={(event) => { if (busy) event.preventDefault() }}
        onClose={() => showView('settings')}>
        <h2 id="profile-settings-title">{titles[view]}</h2>
        {view === 'delete' ? (
          <>
            <p id="delete-account-description">
              This permanently deletes your account, all your patient profiles, and all their saved medications.
              Enter your current password to confirm.
            </p>
            <form onSubmit={confirmDeletion}>
              <fieldset className="profile-fields" disabled={busy}>
                <label className="field-label" htmlFor="delete-account-password">Current password</label>
                <input id="delete-account-password" name="password" className="text-input" type="password"
                  autoComplete="current-password" maxLength={128} required autoFocus />
                {error && <p className="status error" role="alert">{error}</p>}
                <div className="profile-actions">
                  <button type="button" className="button plain" onClick={() => showView('settings')}>Cancel</button>
                  <button type="submit" className="button danger">{busy ? 'Deleting…' : 'Delete permanently'}</button>
                </div>
              </fieldset>
            </form>
          </>
        ) : view === 'recovery' ? (
          <form onSubmit={saveRecoveryCode}>
            <fieldset className="profile-fields" disabled={busy}>
              <p>Set up a recovery code or replace the one you’ve already saved. Any old code stops working when you save.</p>
              <label className="field-label" htmlFor="recovery-settings-password">Current password</label>
              <input id="recovery-settings-password" name="password" className="text-input" type="password"
                autoComplete="current-password" maxLength={128} required />
              <RecoveryCode />
              {error && <p className="status error" role="alert">{error}</p>}
              <div className="profile-actions">
                <button type="submit" className="button primary">{busy ? 'Saving…' : 'Save recovery code'}</button>
                <button type="button" className="button plain" onClick={() => showView('settings')}>Cancel</button>
              </div>
            </fieldset>
          </form>
        ) : view === 'edit' ? (
          <form onSubmit={saveProfile}>
            <fieldset className="profile-fields" disabled={busy}>
              <PersonNameFields idPrefix="profile" firstName={caretaker.first_name} lastName={caretaker.last_name} />
              <label className="field-label" htmlFor="profile-username">Username</label>
              <input id="profile-username" name="username" className="text-input" autoComplete="username"
                defaultValue={caretaker.username} required minLength={3} maxLength={40}
                pattern={USERNAME_PATTERN} aria-describedby="profile-username-hint" />
              <p className="hint" id="profile-username-hint">Use 3–40 letters, numbers, dots, underscores or hyphens.</p>
              {error && <p className="status error" role="alert">{error}</p>}
              <div className="profile-actions">
                <button type="submit" className="button primary">{busy ? 'Saving…' : 'Save profile'}</button>
                <button type="button" className="button plain" onClick={() => showView('settings')}>Cancel</button>
              </div>
            </fieldset>
          </form>
        ) : (
          <>
            {displayName && <p className="item-name">{displayName}</p>}
            <p className="hint">@{caretaker.username}</p>
            <div className="profile-actions">
              <button type="button" className="button primary" onClick={() => showView('edit')}>Edit profile</button>
              <button type="button" className="button plain" onClick={() => showView('recovery')}>Recovery code</button>
            </div>
            {message && <p className="hint" role="status">{message}</p>}
            {error && <p className="status error" role="alert">{error}</p>}
            <div className="profile-actions account-actions">
              <button type="button" className="button plain" disabled={busy} onClick={() => dialog.current?.close()}>Done</button>
              <button type="button" className="button plain" disabled={busy} onClick={logout}>Log out</button>
              <button type="button" className="button danger" disabled={busy} onClick={() => showView('delete')}>Delete account</button>
            </div>
          </>
        )}
      </dialog>
    </>
  )
}
