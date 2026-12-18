import type { Medication } from '../types'
import { errorText, readJson } from './api'

export type Caretaker = { id: number; username: string; first_name: string | null; last_name: string | null }
export type Patient = { id: number; name: string; first_name: string | null; last_name: string | null }
export type PatientProfile = Patient & { medications: Medication[]; foods: string; drinks: string; allergies: string; habits: string }
export const USERNAME_PATTERN = '[A-Za-z0-9_.\\-]{3,40}'

export class ProfileRequestError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

export async function profileRequest<T>(path: string, action: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(`/api${path}`, { ...options, headers, cache: 'no-store' })
  if (!response.ok) {
    throw new ProfileRequestError(errorText(await readJson(response), response, action), response.status)
  }
  return response.status === 204 ? undefined as T : await response.json()
}
