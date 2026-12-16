import { useId, useState } from 'react'

function generateRecoveryCode() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('').toUpperCase()
  return hex.match(/.{8}/g)?.join('-') ?? hex
}

export default function RecoveryCode() {
  const titleId = useId()
  const [code, setCode] = useState(generateRecoveryCode)
  const [saved, setSaved] = useState(false)
  const [copyMessage, setCopyMessage] = useState('')

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(code)
      setCopyMessage('Recovery code copied.')
    } catch {
      setCopyMessage('Select the code to copy it, or take a screenshot.')
    }
  }

  return (
    <section className="recovery-code" aria-labelledby={titleId}>
      <h3 className="item-name" id={titleId}>Save your recovery code</h3>
      <p className="hint">
        Take a screenshot or save the code somewhere private, such as a password manager.
        You’ll need it if you forget your password. The app can’t show it again after you leave this form.
      </p>
      <code className="recovery-code-value">{code}</code>
      <input type="hidden" name="new_recovery_code" value={code} />
      <div className="recovery-code-actions">
        <button type="button" className="button plain" onClick={() => void copyCode()}>Copy code</button>
        <button type="button" className="link-button" onClick={() => {
          setCode(generateRecoveryCode())
          setSaved(false)
          setCopyMessage('')
        }}>Generate another code</button>
      </div>
      {copyMessage && <p className="hint" role="status">{copyMessage}</p>}
      <label className="recovery-code-check">
        <input type="checkbox" name="recovery_saved" required checked={saved}
          onChange={(event) => setSaved(event.target.checked)} />
        I saved this recovery code somewhere safe.
      </label>
    </section>
  )
}
