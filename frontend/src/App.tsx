import { useCallback, useEffect, useState } from 'react'
import PageLink from './components/PageLink'
import ProfileSettings from './components/ProfileSettings'
import ThemeToggle from './components/ThemeToggle'
import { LogoMark } from './components/icons'
import { ProfileRequestError, profileRequest } from './lib/profiles'
import type { Caretaker } from './lib/profiles'
import { usePage } from './lib/router'
import CaretakerLogin from './pages/CaretakerLogin'
import HowItWorks from './pages/HowItWorks'
import PatientProfiles from './pages/PatientProfiles'

const APP_NAME = 'Medication Interaction Explainer'

export default function App() {
  const page = usePage()
  const showingGuide = page === 'how-it-works'
  const [caretaker, setCaretaker] = useState<Caretaker | null>()
  const [sessionError, setSessionError] = useState('')
  const [sessionAttempt, setSessionAttempt] = useState(0)
  const clearSession = useCallback(() => {
    setCaretaker(null)
  }, [])

  useEffect(() => {
    document.title = showingGuide ? `How it works · ${APP_NAME}` : APP_NAME
  }, [showingGuide])

  useEffect(() => {
    const controller = new AbortController()
    void profileRequest<Caretaker>('/auth/session', 'Loading your session', { signal: controller.signal })
      .then((session) => { if (!controller.signal.aborted) setCaretaker(session) })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        if (error instanceof ProfileRequestError && error.status === 401) clearSession()
        else setSessionError(error instanceof Error ? error.message : 'Could not reach the app server.')
      })
    return () => controller.abort()
  }, [clearSession, sessionAttempt])

  return (
    <div className="app">
      <header className="site-header">
        <div className="container header-inner">
          <PageLink to="check" className="brand">
            <span className="brand-mark"><LogoMark size={18} /></span>
            <span className="brand-name">{APP_NAME}</span>
          </PageLink>
          <div className="header-actions no-print">
            <PageLink to="how-it-works" className="header-link">How it works</PageLink>
            <ThemeToggle />
            {caretaker && (
              <ProfileSettings key={caretaker.id} caretaker={caretaker}
                onProfileChanged={setCaretaker} onSignedOut={clearSession} />
            )}
          </div>
        </div>
      </header>

      {showingGuide && <HowItWorks />}
      {caretaker ? (
        <div className="workspace" hidden={showingGuide}>
          <PatientProfiles key={caretaker.id} visible={!showingGuide} onSessionExpired={clearSession} />
        </div>
      ) : !showingGuide && (
        caretaker === null ? <CaretakerLogin onLogin={setCaretaker} /> : (
          <main className="container page-main">
            {sessionError ? (
              <>
                <p className="status error" role="alert">{sessionError}</p>
                <button type="button" className="button plain" onClick={() => {
                  setSessionError('')
                  setSessionAttempt((attempt) => attempt + 1)
                }}>Try again</button>
              </>
            ) : <p role="status">Loading your session…</p>}
          </main>
        )
      )}

      <footer className="site-footer">
        <div className="container">
          Medication names and drug classes from RxNorm and RxClass, U.S. National Library of Medicine. Label text from
          openFDA and DailyMed. This product uses publicly available data from the NLM; NLM is not responsible for the
          product and does not endorse or recommend this or any other product.
        </div>
      </footer>
    </div>
  )
}
