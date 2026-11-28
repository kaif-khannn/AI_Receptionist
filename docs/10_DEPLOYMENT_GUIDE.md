# 10 — Deployment guide

## Environments
| | Local | Staging (free) | Production (paid, at first customer) |
|---|---|---|---|
| Backend + worker | Your PC + Cloudflare tunnel | Oracle Cloud Always Free A1 VM (London), Docker + Caddy, deployed over Tailscale ([runbook](../infrastructure/oracle/README.md)) | Fly.io / Railway / Render, London/EU, ≥2 instances |
| Database | Neon free or Docker Postgres | Neon free (branch) | Neon paid, London, point-in-time restore |
| Voice | Vapi browser calls (trial credit) | Same | Vapi paid + Twilio UK number with fallback |
| LLM / embeddings | Gemini free tier (test data only) | Same | Paid tier, no-training terms |
| Frontend | Vite dev server | Cloudflare Pages | Cloudflare Pages |
| Files | Local disk | Local disk | Cloudflare R2 |
| Email | Resend free | Resend free | Resend paid, own domain (SPF/DKIM) |
| Monitoring | Logs | Sentry free + UptimeRobot | Same + alerting |

## Upgrade checklist (when the first customer signs)
- [ ] Neon paid plan, London region, PITR enabled; restore tested
- [ ] Backend + worker on paid hosting, `FORWARDED_ALLOW_IPS` set to the platform proxy range
- [ ] `ENVIRONMENT=production` (disables API docs)
- [ ] Paid LLM tier with no-training terms
- [ ] Vapi paid; Twilio UK number (regulatory bundle approved) with fallback URL to the owner's mobile
- [ ] Email on own domain with SPF/DKIM/DMARC
- [ ] Sentry alerts and uptime checks on `/health/ready`
- [ ] DPAs signed with customer and subprocessors; privacy notice published
- [ ] Separate staging and production secrets

- [ ] Neon scale-to-zero disabled (see decision D12 in [02_SYSTEM_ARCHITECTURE.md](02_SYSTEM_ARCHITECTURE.md))

## Staging on Oracle Always Free
Setup runbook: [infrastructure/oracle/README.md](../infrastructure/oracle/README.md). Stack: [infrastructure/staging/](../infrastructure/staging/).
- The VM holds no data. The database is Neon; the VM can be rebuilt from the runbook in ~30 minutes.
- Only ports 80/443 are public. SSH is reachable only over Tailscale.
- Owner (migration) credentials live only in GitHub secrets; the VM's `.env` has the non-owner `app_user` URL.
- Migrations must be backward compatible (expand → deploy → contract) because they run before the deploy and a failed deploy rolls back to the previous image.
- **Open item before the dashboard goes on staging:** auth cookies are `SameSite=Lax`, so the dashboard and the API must be on the same site. With an `sslip.io` API host and a `pages.dev` dashboard they are not. Either put both under one domain (`app.` / `api.`) or proxy `/api` through a Cloudflare Pages Function.

## CI/CD
GitHub Actions:
- `.github/workflows/ci.yml`: backend lint/types/tests, frontend lint/types/build, backend image build for amd64 + arm64.
- `.github/workflows/deploy-staging.yml`: after CI passes on `main`, builds the arm64 image to GHCR, runs migrations, deploys over Tailscale with automatic rollback on a failed health check. Disabled until the repository variable `STAGING_ENABLED=true`.

## Backups and recovery
Neon PITR in production. Quarterly restore drill into a Neon branch. Document RPO/RTO in Phase 9.
