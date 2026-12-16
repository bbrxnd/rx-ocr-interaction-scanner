import { useRef, useState } from 'react'
import BackToPatients from '../components/BackToPatients'
import DeletePatient from '../components/DeletePatient'
import EditPatient from '../components/EditPatient'
import CheckResults from '../components/results/CheckResults'
import MedicationSearch from '../components/add-medication/MedicationSearch'
import { errorText, readJson } from '../lib/api'
import { describeMedication } from '../lib/format'
import { prefersReducedMotion } from '../lib/motion'
import { ProfileRequestError, profileRequest } from '../lib/profiles'
import type { Patient, PatientProfile } from '../lib/profiles'
import type { CheckResponse, Medication } from '../types'

const MAX_MEDICATIONS = 10

type Props = {
  patient: PatientProfile
  visible: boolean
  onBack: () => void
  onEdited: (patient: Patient) => void
  onDeleted: () => void
  onSessionExpired: () => void
}

export default function MedicationCheck({ patient, visible, onBack, onEdited, onDeleted, onSessionExpired }: Props) {
  const [medications, setMedications] = useState(patient.medications)
  const [result, setResult] = useState<CheckResponse | null>(null)
  const [checkedAt, setCheckedAt] = useState(() => new Date())
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const listVersion = useRef(0) // results from before a list change are thrown away
  const resultsRef = useRef<HTMLElement>(null)

  async function saveMedication(medication: Medication, remove = false): Promise<boolean> {
    if (saving) return false
    setSaving(true)
    setSaveError('')
    const path = `/patients/${patient.id}/medications`
    try {
      const next = remove
        ? await profileRequest<Medication[]>(`${path}/${medication.rxcui}`, 'Removing the medication', { method: 'DELETE' })
        : await profileRequest<Medication[]>(path, 'Saving the medication', {
            method: 'POST', body: JSON.stringify(medication),
          })
      listVersion.current++
      setMedications(next)
      setResult(null)
      setError('')
      setChecking(false)
      return true
    } catch (error) {
      if (error instanceof ProfileRequestError && error.status === 401) onSessionExpired()
      else setSaveError(error instanceof Error ? error.message : 'Could not save the medication list.')
      return false
    } finally {
      setSaving(false)
    }
  }

  async function runCheck() {
    if (medications.length < 2 || checking) return
    const version = listVersion.current
    setChecking(true)
    setError('')
    setResult(null)

    const results = resultsRef.current
    if (results && results.getBoundingClientRect().top > window.innerHeight * 0.75) {
      results.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' })
    }
    try {
      const response = await fetch('/api/check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rxcuis: medications.map((medication) => medication.rxcui) }),
      })
      const body = await readJson<CheckResponse>(response)
      if (!response.ok || !body.pairs || !body.medications) throw new Error(errorText(body, response, 'The check'))
      if (version === listVersion.current) {
        setResult({ pairs: body.pairs, medications: body.medications })
        setCheckedAt(new Date())
      }
    } catch (checkError) {
      if (version === listVersion.current) {
        setError(checkError instanceof Error ? checkError.message : 'Could not reach the app server.')
      }
    } finally {
      if (version === listVersion.current) setChecking(false)
    }
  }

  return (
    <main className="container page-main">
      <div className="patient-profile-actions no-print">
        <BackToPatients onBack={onBack} disabled={saving} />
        <EditPatient patient={patient} disabled={saving} onEdited={onEdited} onSessionExpired={onSessionExpired} />
        <DeletePatient patient={patient} disabled={saving} onDeleted={onDeleted} onSessionExpired={onSessionExpired} />
      </div>
      <div className="hero">
        {visible && <h1 id="page-title" tabIndex={-1}>{patient.name}</h1>}
        <p className="item-meta">Patient ID #{patient.id}</p>
        <p className="hero-note">Not medical advice. Consult a pharmacist for further clarification</p>
      </div>

      <div className="layout">
        <section className="panel meds-panel" aria-labelledby="meds-heading">
          <div className="panel-head">
            <h2 id="meds-heading">Medications</h2>
            <span className="count">{medications.length} of {MAX_MEDICATIONS}</span>
          </div>

          {visible && (
            <div className="panel-body no-print">
              <fieldset className="profile-fields" disabled={saving}>
                <MedicationSearch
                  addedRxcuis={medications.map((medication) => medication.rxcui)}
                  full={medications.length >= MAX_MEDICATIONS}
                  onAdd={saveMedication}
                />
              </fieldset>
              {saving && <p className="hint" role="status">Saving medication list…</p>}
              {saveError && <p className="status error" role="alert">{saveError}</p>}
            </div>
          )}

          {medications.length > 0 ? (
            <ol className="med-list" aria-label="Medication list">
              {medications.map((medication) => (
                <li key={medication.rxcui}>
                  <div>
                    <div className="item-name">{medication.name}</div>
                    <div className="item-meta">{describeMedication(medication)}</div>
                  </div>
                  <button
                    type="button"
                    className="link-button no-print"
                    aria-label={`Remove ${medication.name}`}
                    disabled={saving}
                    onClick={() => void saveMedication(medication, true)}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ol>
          ) : (
            <p className="med-empty">No medications yet.</p>
          )}

          <div className="panel-foot no-print">
            <button
              type="button"
              className="button primary wide"
              disabled={medications.length < 2 || checking || saving}
              onClick={() => void runCheck()}
            >
              {checking && <span className="spinner" aria-hidden="true" />}
              {checking ? 'Checking labels…' : 'Check interactions'}
            </button>
            <p className="hint">
              {medications.length < 2 ? 'Add at least two medications. ' : ''}
              Changes are saved automatically to this patient’s profile.
            </p>
          </div>
        </section>

        <section
          ref={resultsRef}
          className="results-column"
          aria-label="Results"
          aria-live="polite"
          aria-busy={checking}
        >
          {!result && !checking && !error && (
            <div className="results-empty">
              <h2>What the labels say</h2>
              <p>
                Add at least two medications, then select Check interactions. For each pair, you'll see the exact
                sentences from the FDA labels that mention the other medicine.
              </p>
              <ul className="legend" aria-label="What the colors mean">
                <li>
                  <span className="dot serious" />
                  <strong>Serious</strong>
                  <span>A boxed warning, or the label says not to take them together</span>
                </li>
                <li>
                  <span className="dot warning" />
                  <strong>Warning</strong>
                  <span>Another label warning that mentions the other medicine</span>
                </li>
                <li>
                  <span className="dot shared" />
                  <strong>Same ingredient or type</strong>
                  <span>Taking both could mean a double dose</span>
                </li>
              </ul>
            </div>
          )}
          {checking && (
            <>
              <p className="status">Looking up {medications.length} FDA labels and comparing every pair…</p>
              {/* Placeholder cards while the check runs */}
              {[1, 2].map((placeholder) => (
                <div className="skeleton-card" key={placeholder} aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
              ))}
            </>
          )}
          {error && <p className="status error" role="alert">{error}</p>}
          {result && <CheckResults result={result} checkedAt={checkedAt} />}
        </section>
      </div>
    </main>
  )
}
