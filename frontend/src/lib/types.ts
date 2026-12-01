// Shapes returned by the backend API (see backend/app/schemas).

export type Role = 'owner' | 'manager' | 'engineer'

export interface Me {
  user: { id: string; email: string; full_name: string; role: Role }
  tenant: { id: string; name: string; slug: string; ai_enabled: boolean }
}

export interface OpeningHours {
  weekday: number // 0 = Monday
  opens_at: string // "08:00:00"
  closes_at: string
}

export type EmergencyPolicy = 'transfer' | 'callback'

export interface Business {
  company_name: string
  timezone: string
  phone_e164: string | null
  email: string | null
  website: string | null
  address_line1: string | null
  address_line2: string | null
  town: string | null
  postcode: string | null
  transfer_number_e164: string | null
  fallback_number_e164: string | null
  emergency_policy: EmergencyPolicy
  gas_safe_number: string | null
  gas_safe_verified: boolean
  ai_enabled: boolean
  hours: OpeningHours[]
}

export type ServiceCategory =
  | 'boiler_repair'
  | 'boiler_installation'
  | 'boiler_servicing'
  | 'heating'
  | 'air_conditioning'
  | 'other'

export interface Service {
  id: string
  name: string
  category: ServiceCategory
  description: string | null
  default_duration_min: number
  active: boolean
}

export type PriceType = 'fixed' | 'from' | 'quote'

export interface PackageFeature {
  feature: string
  included: boolean
  conditions: string | null
}

export interface Package {
  id: string
  service_id: string
  name: string
  description: string | null
  price_type: PriceType
  price_minor: number | null
  currency: string
  active: boolean
  sort_order: number
  features: PackageFeature[]
  price_display: string
}

export interface WorkingHours {
  weekday: number
  starts_at: string
  ends_at: string
}

export interface Engineer {
  id: string
  name: string
  phone_e164: string | null
  email: string | null
  gas_safe_id: string | null
  active: boolean
  service_ids: string[]
  hours: WorkingHours[]
}

export interface Contact {
  name: string | null
  phone_e164: string | null
  email: string | null
  postcode: string | null
}

export type LeadStatus =
  | 'new'
  | 'qualified'
  | 'callback_required'
  | 'quoted'
  | 'booked'
  | 'completed'
  | 'not_interested'
  | 'lost'
  | 'cancelled'
  | 'duplicate'

export type Urgency = 'routine' | 'soon' | 'urgent' | 'emergency'

export interface Lead {
  id: string
  status: LeadStatus
  urgency: Urgency
  summary: string | null
  postcode: string | null
  preferred_time: string | null
  service_id: string | null
  service_name: string | null
  source_call_id: string | null
  created_at: string
  contact: Contact
}

export type CallbackStatus = 'open' | 'done' | 'cancelled'

export interface Callback {
  id: string
  status: CallbackStatus
  priority: 'normal' | 'urgent'
  reason: string
  preferred_time: string | null
  due_at: string | null
  created_at: string
  call_id: string | null
  contact: Contact
}

export interface CallSummary {
  id: string
  started_at: string
  duration_s: number | null
  caller_e164: string | null
  routing: string
  outcome: string | null
  ended_reason: string | null
  contact_name: string | null
  has_lead: boolean
}

export interface CallDetail extends CallSummary {
  cost_usd: string | null
  summary: string | null
  transcript: { speaker: 'caller' | 'agent'; content: string; offset_ms: number | null }[]
  lead: Lead | null
  callbacks: Callback[]
}

export type BookingStatus = 'confirmed' | 'cancelled' | 'completed'

export interface Booking {
  id: string
  status: BookingStatus
  source: 'voice' | 'dashboard'
  starts_at: string
  ends_at: string
  when: string
  service_id: string
  service_name: string
  engineer_id: string
  engineer_name: string
  contact_name: string | null
  contact_phone_e164: string | null
  address_line1: string | null
  postcode: string | null
  notes: string | null
  call_id: string | null
}

export type KnowledgeStatus = 'draft' | 'approved' | 'archived'
export type KnowledgeCategory = 'faq' | 'policy' | 'warranty' | 'service_info' | 'area' | 'other'

export interface KnowledgeEntry {
  id: string
  title: string
  category: KnowledgeCategory
  content: string
  status: KnowledgeStatus
  version: number
  replaces_id: string | null
  pending_draft_id: string | null
  approved_at: string | null
  updated_at: string
  warnings: string[]
}

export interface KnowledgeTest {
  would_answer: boolean
  threshold: number
  hits: { id: string; title: string; status: KnowledgeStatus; score: number; confident: boolean }[]
}

export interface KnowledgeGap {
  question: string
  asked_at: string
  call_id: string | null
}
