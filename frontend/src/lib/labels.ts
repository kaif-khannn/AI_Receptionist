import type { BadgeTone } from '../components/ui'
import type { LeadStatus, Urgency } from './types'

export const OUTCOMES: Record<string, { label: string; tone: BadgeTone }> = {
  emergency_escalated: { label: 'Emergency', tone: 'red' },
  booking_confirmed: { label: 'Booked', tone: 'green' },
  callback_requested: { label: 'Callback', tone: 'amber' },
  lead_created: { label: 'Enquiry', tone: 'blue' },
  transferred: { label: 'Transferred', tone: 'slate' },
  information_only: { label: 'Info only', tone: 'slate' },
  forwarded_to_fallback: { label: 'Forwarded (AI off)', tone: 'amber' },
  missed: { label: 'Missed', tone: 'red' },
  failed: { label: 'Failed', tone: 'red' },
}

export function outcome(value: string | null): { label: string; tone: BadgeTone } {
  return value ? (OUTCOMES[value] ?? { label: value, tone: 'slate' }) : { label: 'In progress', tone: 'blue' }
}

export const URGENCY_TONE: Record<Urgency, BadgeTone> = {
  routine: 'slate',
  soon: 'blue',
  urgent: 'amber',
  emergency: 'red',
}

export const LEAD_STATUSES: LeadStatus[] = [
  'new',
  'qualified',
  'callback_required',
  'quoted',
  'booked',
  'completed',
  'not_interested',
  'lost',
  'cancelled',
  'duplicate',
]
