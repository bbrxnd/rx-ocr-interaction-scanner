import { ArrowLeftIcon } from './icons'

type Props = {
  onBack: () => void
  disabled?: boolean
}

export default function BackToPatients({ onBack, disabled }: Props) {
  return (
    <div className="patient-toolbar no-print">
      <button type="button" className="button outline" disabled={disabled} onClick={onBack}>
        <ArrowLeftIcon />
        Back to patients
      </button>
    </div>
  )
}
