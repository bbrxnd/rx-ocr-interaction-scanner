import { useRef, useState } from 'react'
import { ProfileRequestError, profileRequest } from '../lib/profiles'
import type { Patient } from '../lib/profiles'

type Props = {
  patient: Patient
  disabled: boolean
  onDeleted: () => void
  onSessionExpired: () => void
}

export default function DeletePatient({ patient, disabled, onDeleted, onSessionExpired }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')

  async function confirmDelete() {
    if (deleting) return
    setDeleting(true)
    setError('')
    try {
      await profileRequest<void>(`/patients/${patient.id}`, 'Deleting the patient', { method: 'DELETE' })
      dialog.current?.close()
      onDeleted()
    } catch (error) {
      if (error instanceof ProfileRequestError && error.status === 401) onSessionExpired()
      else if (error instanceof ProfileRequestError && error.status === 404) {
        dialog.current?.close()
        onDeleted()
      } else {
        setError(error instanceof Error ? error.message : 'Could not delete the patient.')
      }
    } finally {
      setDeleting(false)
    }
  }

  return (
    <>
      <button type="button" className="button plain delete-patient" disabled={disabled} onClick={() => {
        setError('')
        dialog.current?.showModal()
      }}>
        Delete patient
      </button>
      <dialog ref={dialog} className="profile-dialog" aria-labelledby="delete-patient-title"
        aria-describedby="delete-patient-description" onCancel={(event) => {
          if (deleting) event.preventDefault()
        }}>
        <h2 id="delete-patient-title">Delete {patient.name}?</h2>
        <p id="delete-patient-description">This permanently deletes patient #{patient.id} and all their saved medications.</p>
        {error && <p className="status error" role="alert">{error}</p>}
        <div className="profile-actions">
          <button type="button" className="button plain" autoFocus disabled={deleting} onClick={() => dialog.current?.close()}>
            Cancel
          </button>
          <button type="button" className="button danger" disabled={deleting} onClick={() => void confirmDelete()}>
            {deleting ? 'Deleting…' : 'Delete permanently'}
          </button>
        </div>
      </dialog>
    </>
  )
}
