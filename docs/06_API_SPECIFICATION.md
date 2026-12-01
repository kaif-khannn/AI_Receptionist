# 06 — API specification

Interactive spec: `/docs` (non-production). The frontend's TypeScript client is generated from `/openapi.json`.

## Conventions
- Versioned under `/api/v1`. Provider webhooks under `/api/v1/voice/*` and `/api/v1/webhooks/*`, separate from dashboard routes.
- Auth: httpOnly secure cookies (access + rotating refresh token). Tenant derived from the session.
- Every response carries `x-request-id`.
- Mutating requests that may be retried accept an `Idempotency-Key` header.
- Errors: `{"error": {"code": "booking_conflict", "message": "…", "request_id": "…"}}`.
- Conflicts → `409`; validation → `422`; auth → `401/403`; rate limit → `429`.

## Endpoints
| Method | Path | Purpose | Phase |
|---|---|---|---|
| GET | /health/live, /health/ready | Probes | 0 ✅ |
| POST | /api/v1/auth/signup, /login, /logout, /refresh | Session | 1 ✅ |
| GET | /api/v1/me | Current user + tenant | 1 ✅ |
| GET/PATCH | /api/v1/business | Business profile (UK phone/postcode normalised) | 2 ✅ |
| PUT | /api/v1/business/hours | Replace opening hours | 2 ✅ |
| PUT | /api/v1/business/ai | Kill switch (owner only) | 2 ✅ |
| CRUD | /api/v1/services | Services; 409 on duplicate name or delete-with-packages | 2 ✅ |
| CRUD | /api/v1/packages | Packages with features; prices in pence + `price_display` | 2 ✅ |
| GET/PUT | /api/v1/service-areas | Covered postcode areas/districts | 2 ✅ |
| POST | /api/v1/service-areas/check | Is a postcode covered? | 2 ✅ |
| CRUD | /api/v1/engineers | Engineers with skills and weekly hours | 2 ✅ |
| GET/POST/DELETE | /api/v1/engineers/{id}/time-off | Holidays, sickness | 2 ✅ |

**Roles:** owner and manager can change configuration; engineer is read-only; the AI kill switch is owner-only. Other tenants' resources return 404.
| POST | /api/v1/voice/inbound | Vapi assistant-request | 3 ✅ |
| POST | /api/v1/voice/tool-calls | Vapi tool calls | 3 ✅ |
| POST | /api/v1/voice/events | Vapi status / end-of-call | 3 ✅ |
| GET | /api/v1/calls, /calls/{id} | Call history + transcript | 44 ✅ |
| GET/POST/PATCH | /api/v1/leads | Leads | 44 ✅ |
| GET/PATCH | /api/v1/callbacks | Callback tasks | 44 ✅ |
| POST | /api/v1/bookings/check | Availability | 5 ✅ |
| GET/POST/PATCH | /api/v1/bookings | List / create / reschedule / cancel / complete | 5 ✅ |
| POST | /api/v1/integrations/calendar | Google Calendar OAuth | 5 |
| GET/POST/PATCH | /api/v1/knowledge | List by status / add draft / edit (a live answer's edit becomes a new draft version) | 6 ✅ |
| POST | /api/v1/knowledge/{id}/approve, /archive | Make a draft live (archives the version it replaces) / withdraw | 6 ✅ |
| POST | /api/v1/knowledge/test | What the AI would find for a question, with scores | 6 ✅ |
| GET | /api/v1/knowledge/gaps | Questions the AI couldn't answer (last 30 days) | 6 ✅ |
| POST | /api/v1/knowledge/upload | Upload PDF / Word (needs pypdf, python-docx) | later |
| GET | /api/v1/dashboard/overview, /reports | Stats | 7 |

## Lists and pagination (Phase 4)
`GET /calls`, `/leads` and `/callbacks` return newest first (callbacks: urgent first, then
oldest first) with `limit` (1-100, default 50) and `before=<timestamp>` for the next page.
`GET /leads?status=…` and `GET /callbacks?status=open|done|cancelled` filter.
