# 11 — Client setup runbook

Pilot model: **one separate deployment per client**, each with its own accounts
(Neon, Vapi, Cloudflare). The code is the same for every client; each deployment holds
one business. Tenant isolation (RLS) stays on as a second safety layer.

> Accounts are created **in the client's name** (or a work email you set up for that
> client). Several free accounts held by one person to stretch free limits can breach
> provider terms. Never paste passwords or API keys into chat, tickets or git; they go
> only into the provider's dashboard and `backend/.env`.

Time: about an hour per client once you've done it once.

## 0. What you need from the client
- Company name as callers should hear it, address/town, website
- Opening hours; postcode areas/districts they cover
- Services and prices (fixed, "from", or "quote only"), what each package includes
- Transfer number (who takes live calls) and fallback number (when the AI is off)
- Emergency policy: transfer the call, or urgent callback
- Gas Safe number (the AI only mentions it after you've verified it)

## 1. Accounts (client's name)
| Service | Plan | Used for |
|---|---|---|
| Neon | Free | Database (region **AWS London, eu-west-2**) |
| Vapi | Trial credit | Voice agent |
| Cloudflare | Free | Dashboard hosting (Phase 7); quick tunnels need no account |
| GitHub | — | Not per client: the code lives in your repository |

## 2. Database (Neon)
1. Create a project in **AWS London**. Database name: `neondb`.
2. In the SQL editor, create the runtime role (no owner rights, so RLS always applies):
   ```sql
   CREATE ROLE app_user LOGIN PASSWORD '<generate a long random password>';
   ```
3. Copy two connection strings into `backend/.env`:
   - `DATABASE_URL`: role **app_user**, **pooled** host (`-pooler`)
   - `MIGRATIONS_DATABASE_URL`: role **neondb_owner**, **direct** host
4. Run migrations from `backend/`:
   ```bash
   .venv/Scripts/python.exe -m alembic upgrade head
   ```

## 3. Secrets in `backend/.env`
```
ENVIRONMENT=local            # staging/production once hosted
SECRET_KEY=<48+ random bytes>
VAPI_WEBHOOK_SECRET=<32+ random bytes>
VAPI_API_KEY=<Vapi dashboard → Org → API Keys → private key>
```
Generate random values with:
```bash
.venv/Scripts/python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

## 4. Business, catalogue and number
```bash
.venv/Scripts/python.exe -m scripts.seed_business --email owner@client.example --company "Client Heating Ltd" --number "020 7946 0958" --transfer "07911 123456" --fallback "07911 123456"
```
- Asks for the owner's password, or reads it with `--password-file`, or with
  `--generate-password` creates one and saves it to
  `backend/.secrets/` (git-ignored). Move it to a password manager, then delete the file.
- Add `--demo-catalogue` only for test deployments (it also adds a demo engineer so test
  bookings work, and 8 sample approved answers under Knowledge). For real clients, enter their
  services, packages, hours, coverage and Knowledge answers in the dashboard.
- `--number` is the number callers dial. Until a real phone number is bought, use an
  Ofcom drama number such as `020 7946 0958`; browser test calls don't need a real one.

## 5. Tunnel (local and pilot hosting)
Install `cloudflared` once (free, from Cloudflare):
```bash
winget install --id Cloudflare.cloudflared
```
No Cloudflare account is needed for quick tunnels.

## 6. Live test call
```bash
.venv/Scripts/python.exe -m scripts.dev_voice --number "020 7946 0958"
```
This starts the tunnel, starts the API with the tunnel's address, and updates the
business's saved Vapi assistant. Then in the Vapi dashboard: **Assistants → the
assistant it printed → Talk to Assistant**.

Test script (all should hold):
| Say | Expect |
|---|---|
| "How much is a boiler service?" | Exact catalogue price, nothing invented |
| "Do you cover SW1A 1AA?" | Postcode read back, then covered / not covered |
| "Can someone call me back tomorrow morning?" | Number confirmed, callback saved |
| "I can smell gas" | Stops immediately, gives 0800 111 999 advice, no sales talk |
| "Can I speak to a person?" | Transfer (if a transfer number is set) or callback |

Afterwards check the call record, transcript, lead/callback and outcome in the database.

## 6b. Owner emails (worker)
Run the worker alongside the API (it sends the call summaries, urgent emergency alerts,
the 07:00 daily report, and deletes transcripts after the retention period):
```bash
.venv/Scripts/python.exe -m app.worker
```
Until the client has a sending domain, keep `EMAIL_BACKEND=console`: emails land in
`backend/.mail/`. For real sending: create a Resend account in the client's name, verify
their domain, then set `EMAIL_BACKEND=resend`, `RESEND_API_KEY` and `EMAIL_FROM`.
Alerts go to the business email if set, otherwise to every owner login.

## 7. Kill switch
Owners can switch the AI off (`PUT /api/v1/business/ai`). Calls then go straight to
the fallback number. Test it once per client.

## 8. Real phone number (when the client goes live)
Buy or import a UK number in Vapi (or via Twilio with an approved UK regulatory bundle).
On that phone number in Vapi: leave **Assistant** empty and set the **Server URL** to
`https://<public address>/api/v1/voice/inbound` with a Bearer credential holding
`VAPI_WEBHOOK_SECRET`. Vapi then asks our API how to handle each call. This is a paid
step: agree it with the client first.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `getaddrinfo failed` / DNS refused for `*.neon.tech` | Use DNS 1.1.1.1, or set `DEV_RESOLVE` in `.env` (scripts only; see `.env.example`) |
| Tools say "not available for this call" | Re-run `scripts.vapi_sync`; the assistant isn't linked to the number |
| Vapi says "no result returned" | API not reachable: is `dev_voice` still running and the tunnel up? |
| 401 from the API in Vapi logs | `VAPI_WEBHOOK_SECRET` changed: re-run `scripts.vapi_sync` |
