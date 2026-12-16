import { useEffect, useRef, useState } from 'react'
import type { SubmitEvent } from 'react'
import BackToPatients from '../components/BackToPatients'
import { ChevronRightIcon } from '../components/icons'
import { ProfileRequestError, profileRequest } from '../lib/profiles'
import type { Patient, PatientProfile } from '../lib/profiles'
import MedicationCheck from './MedicationCheck'

type WorkspaceProps = {
  visible: boolean
  onSessionExpired: () => void
}

const nameOrder = new Intl.Collator(undefined, { sensitivity: 'base' })
const patientSorts = {
  'name-asc': { label: 'Name (A–Z)', compare: (a: Patient, b: Patient) => nameOrder.compare(a.name, b.name) },
  'name-desc': { label: 'Name (Z–A)', compare: (a: Patient, b: Patient) => nameOrder.compare(b.name, a.name) },
  newest: { label: 'Recently added', compare: (a: Patient, b: Patient) => b.id - a.id },
  oldest: { label: 'Oldest first', compare: (a: Patient, b: Patient) => a.id - b.id },
}
type PatientSort = keyof typeof patientSorts

function normalizeName(name: string) {
  return name.toLocaleLowerCase().normalize('NFD').replace(/\p{M}/gu, '')
}

function profileError(error: unknown, onSessionExpired: () => void): string {
  if (error instanceof ProfileRequestError && error.status === 401) onSessionExpired()
  return error instanceof Error ? error.message : 'Could not reach the app server.'
}

export default function PatientProfiles({ visible, onSessionExpired }: WorkspaceProps) {
  const [patients, setPatients] = useState<Patient[] | null>(null)
  const [selected, setSelected] = useState<Patient | null>(null)
  const [loadError, setLoadError] = useState('')
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [addingPatient, setAddingPatient] = useState(false)
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<PatientSort>('name-asc')
  const patientListScroll = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    void profileRequest<Patient[]>('/patients', 'Loading patients', { signal: controller.signal })
      .then((list) => { if (!controller.signal.aborted) setPatients(list) })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setLoadError(profileError(error, onSessionExpired))
      })
    return () => controller.abort()
  }, [loadAttempt, onSessionExpired])

  function openNewPatient(patient: Patient) {
    setPatients((list) => [...(list ?? []), patient])
    setAddingPatient(false)
    setSelected(patient)
  }

  if (selected) {
    return <PatientDetail key={selected.id} patient={selected} visible={visible}
      onBack={() => setSelected(null)} onEdited={(updated) => {
        setPatients((list) => list?.map((patient) => patient.id === updated.id ? updated : patient) ?? null)
        setSelected(updated)
      }} onDeleted={() => {
        setPatients((list) => list?.filter((patient) => patient.id !== selected.id) ?? null)
        setSelected(null)
      }} onSessionExpired={onSessionExpired} />
  }

  if (addingPatient) {
    return <AddPatient visible={visible} onBack={() => setAddingPatient(false)}
      onCreated={openNewPatient} onSessionExpired={onSessionExpired} />
  }

  const query = search.trim()
  const idQuery = /^#?([0-9]+)$/.exec(query)?.[1]
  const terms = normalizeName(query).split(/\s+/).filter(Boolean)
  const matchingPatients = patients?.filter((patient) => {
    if (idQuery) return String(patient.id) === idQuery
    const name = normalizeName(patient.name)
    return terms.every((term) => name.includes(term))
  }).sort(patientSorts[sort].compare) ?? []

  return (
    <main className="container page-main">
      <div className="hero">
        {visible && <h1 id="page-title" tabIndex={-1}>Your patients</h1>}
        <p className="lede">Select a patient to manage their medication list.</p>
        {patients && (
          <div className="profile-actions">
            <button type="button" className="button primary" onClick={() => setAddingPatient(true)}>
              Add a Patient
            </button>
          </div>
        )}
      </div>
      {loadError && (
        <div>
          <p className="status error" role="alert">{loadError}</p>
          <button type="button" className="button plain" onClick={() => {
            setLoadError('')
            setLoadAttempt((attempt) => attempt + 1)
          }}>Try again</button>
        </div>
      )}
      {!loadError && !patients && <p role="status">Loading patients…</p>}
      {patients && (
        <section className="patients-panel" aria-label="Patient list">
          {patients.length > 0 && (
            <div className="patient-list-controls">
              <div>
                <label htmlFor="patient-search" className="field-label">Search patients</label>
                <input id="patient-search" className="text-input" type="search" placeholder="Name or patient ID"
                  value={search} autoComplete="off" onChange={(event) => {
                    patientListScroll.current = 0
                    setSearch(event.target.value)
                  }} />
              </div>
              <div>
                <label htmlFor="patient-sort" className="field-label">Sort by</label>
                <select id="patient-sort" className="text-input" value={sort} onChange={(event) => {
                  patientListScroll.current = 0
                  setSort(event.target.value as PatientSort)
                }}>
                  {Object.entries(patientSorts).map(([value, option]) => (
                    <option key={value} value={value}>{option.label}</option>
                  ))}
                </select>
              </div>
            </div>
          )}
          {patients.length === 0 && <p className="med-empty">No patients yet.</p>}
          {patients.length > 0 && terms.length > 0 && (
            <p className="hint patient-search-status" role="status">
              {matchingPatients.length === 0
                ? 'No patients match your search.'
                : `${matchingPatients.length} ${matchingPatients.length === 1 ? 'patient' : 'patients'} found.`}
            </p>
          )}
          {matchingPatients.length > 0 && (
            <ol
              className="patient-list"
              role="list"
              ref={(list) => { if (list) list.scrollTop = patientListScroll.current }}
              onScroll={(event) => { patientListScroll.current = event.currentTarget.scrollTop }}
            >
              {matchingPatients.map((patient, index) => (
                <li key={patient.id}>
                  <button type="button" onClick={() => setSelected(patient)}>
                    <span className="patient-row-number" aria-hidden="true">{index + 1}</span>
                    <span className="patient-card-label">
                      <span className="patient-card-name" title={patient.name}>{patient.name}</span>
                      <span className="item-meta">Patient ID #{patient.id}</span>
                    </span>
                    <ChevronRightIcon />
                  </button>
                </li>
              ))}
            </ol>
          )}
          {matchingPatients.length > 2 && <p className="hint">Scroll to see more patients.</p>}
        </section>
      )}
    </main>
  )
}

type AddPatientProps = {
  visible: boolean
  onBack: () => void
  onCreated: (patient: Patient) => void
  onSessionExpired: () => void
}

function AddPatient({ visible, onBack, onCreated, onSessionExpired }: AddPatientProps) {
  const [firstName, setFirstName] = useState('')
  const [lastName, setLastName] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const names = { first_name: firstName.trim(), last_name: lastName.trim() }
  const canSubmit = Boolean(names.first_name && names.last_name) && !saving

  async function createPatient(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canSubmit) return
    setSaving(true)
    setError('')
    try {
      const patient = await profileRequest<Patient>('/patients', 'Adding the patient', {
        method: 'POST', body: JSON.stringify(names),
      })
      onCreated(patient)
    } catch (error) {
      setError(profileError(error, onSessionExpired))
    } finally {
      setSaving(false)
    }
  }

  return (
    <main className="container page-main">
      <BackToPatients onBack={onBack} disabled={saving} />
      <div className="hero">
        {visible && <h1 id="page-title" tabIndex={-1}>Add a Patient</h1>}
      </div>
      <form className="panel profile-form" onSubmit={(event) => void createPatient(event)}>
        <fieldset className="profile-fields" disabled={saving}>
          <label className="field-label" htmlFor="patient-first-name">First name</label>
          <input id="patient-first-name" className="text-input" value={firstName}
            onChange={(event) => setFirstName(event.target.value)} maxLength={80} autoComplete="off" required />
          <label className="field-label" htmlFor="patient-last-name">Last name</label>
          <input id="patient-last-name" className="text-input" value={lastName}
            onChange={(event) => setLastName(event.target.value)} maxLength={80} autoComplete="off" required />
          {error && <p className="status error" role="alert">{error}</p>}
          <div className="profile-actions">
            <button type="submit" className="button primary" disabled={!canSubmit}>
              {saving ? 'Saving…' : 'Save patient'}
            </button>
          </div>
        </fieldset>
      </form>
    </main>
  )
}

type DetailProps = {
  patient: Patient
  visible: boolean
  onBack: () => void
  onEdited: (patient: Patient) => void
  onDeleted: () => void
  onSessionExpired: () => void
}

function PatientDetail({ patient, visible, onBack, onEdited, onDeleted, onSessionExpired }: DetailProps) {
  const [profile, setProfile] = useState<PatientProfile | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    void profileRequest<PatientProfile>(`/patients/${patient.id}`, 'Loading the medication list', { signal: controller.signal })
      .then((loaded) => { if (!controller.signal.aborted) setProfile(loaded) })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setError(profileError(error, onSessionExpired))
      })
    return () => controller.abort()
  }, [patient.id, onSessionExpired])

  if (profile) {
    return <MedicationCheck patient={profile} visible={visible} onBack={onBack}
      onEdited={(updated) => {
        setProfile({ ...profile, ...updated })
        onEdited(updated)
      }}
      onDeleted={onDeleted} onSessionExpired={onSessionExpired} />
  }

  return (
    <main className="container page-main">
      <BackToPatients onBack={onBack} />
      {error ? <p className="status error" role="alert">{error}</p> : <p role="status">Loading medication list…</p>}
    </main>
  )
}
