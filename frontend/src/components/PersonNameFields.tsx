type Props = {
  idPrefix: string
  firstName?: string | null
  lastName?: string | null
  autocomplete?: boolean
}

export default function PersonNameFields({ idPrefix, firstName, lastName, autocomplete = true }: Props) {
  return (
    <>
      <label className="field-label" htmlFor={`${idPrefix}-first-name`}>First name</label>
      <input id={`${idPrefix}-first-name`} name="first_name" className="text-input" autoComplete={autocomplete ? 'given-name' : 'off'}
        defaultValue={firstName ?? ''} maxLength={80} required />
      <label className="field-label" htmlFor={`${idPrefix}-last-name`}>Last name</label>
      <input id={`${idPrefix}-last-name`} name="last_name" className="text-input" autoComplete={autocomplete ? 'family-name' : 'off'}
        defaultValue={lastName ?? ''} maxLength={80} required />
    </>
  )
}
