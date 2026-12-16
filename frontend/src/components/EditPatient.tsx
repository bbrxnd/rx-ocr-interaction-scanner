import { useRef, useState } from 'react'
import type { SubmitEvent } from 'react'
import { ProfileRequestError, profileRequest } from '../lib/profiles'
import type { Patient } from '../lib/profiles'
import PersonNameFields from './PersonNameFields'

type Props = {
  patient: Patient
  disabled: boolean
  onEdited: (patient: Patient) => void
  onSessionExpired: () => void
}

export default function EditPatient({ patient, disabled, onEdited, onSessionExpired }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const legacyName = patient.first_name === null || patient.last_name === null
  const nameParts = patient.name.trim().split(/\s+/)
  const firstName = patient.first_name ?? (nameParts.length > 1 ? nameParts.slice(0, -1).join(' ') : patient.name)
  const lastName = patient.last_name ?? (nameParts.length > 1 ? nameParts[nameParts.length - 1] : '')

  async function savePatient(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saving) return
    const form = new FormData(event.currentTarget)
    const names = {
      first_name: String(form.get('first_name') ?? '').trim(),
      last_name: String(form.get('last_name') ?? '').trim(),
    }
    if (!names.first_name || !names.last_name) {
      setError('Enter the patient’s first and last name.')
      return
    }
    setSaving(true)
    setError('')
    try {
      const updated = await profileRequest<Patient>(`/patients/${patient.id}`, 'Saving the patient', {
        method: 'PATCH', body: JSON.stringify(names),
      })
      dialog.current?.close()
      onEdited(updated)
    } catch (error) {
      if (error instanceof ProfileRequestError && error.status === 401) onSessionExpired()
      else setError(error instanceof Error ? error.message : 'Could not save the patient.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <button type="button" className="button plain patient-edit-button" disabled={disabled}
        aria-haspopup="dialog" onClick={() => {
          setError('')
          dialog.current?.querySelector('form')?.reset()
          dialog.current?.showModal()
        }}>
        Edit patient
      </button>
      <dialog ref={dialog} className="profile-dialog" aria-labelledby="edit-patient-title"
        onCancel={(event) => { if (saving) event.preventDefault() }}>
        <h2 id="edit-patient-title">Edit patient</h2>
        {legacyName && <p className="hint">Check the first and last name before saving.</p>}
        <form onSubmit={(event) => void savePatient(event)}>
          <fieldset className="profile-fields" disabled={saving}>
            <PersonNameFields idPrefix="edit-patient" firstName={firstName} lastName={lastName} autocomplete={false} />
            {error && <p className="status error" role="alert">{error}</p>}
            <div className="profile-actions">
              <button type="submit" className="button primary">{saving ? 'Saving…' : 'Save changes'}</button>
              <button type="button" className="button plain" onClick={() => dialog.current?.close()}>Cancel</button>
            </div>
          </fieldset>
        </form>
      </dialog>
    </>
  )
}
