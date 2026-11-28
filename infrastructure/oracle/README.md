# Staging server on Oracle Cloud Always Free

One Ampere A1 (Arm) VM in London runs the staging API behind Caddy. The database stays
on Neon (same as production). Everything here is rebuildable from this repo in about
30 minutes, so losing the VM loses no data.

```
Vapi / dashboard ──443──► Caddy (auto TLS) ──► api ──► Neon Postgres (London)
GitHub Actions ──Tailscale SSH──► deploy.sh            (no public SSH port)
```

| Always Free resource | Used for |
|---|---|
| Ampere A1: up to 4 OCPU / 24 GB in total | The staging VM (start with 2 OCPU / 12 GB) |
| Block volume: 200 GB in total | 50 GB boot volume |
| Monitoring + Notifications | CPU / memory / VM-down alerts by email |
| Not used | Autonomous Database (no Postgres RLS / pgvector), Load Balancer, Email Delivery |

Never paste passwords, API keys or private keys into chat. They go only into the OCI
console, GitHub secrets, or `/opt/hvac/.env` on the server.

## 1. Account (one-off)

1. Sign up. **Home region: UK South (London), `uk-london-1`.** It cannot be changed later.
2. Turn on MFA for the console user.
3. *Billing → Budgets*: create a budget of **$1** with an alert at 100% to your email.
4. Create only resources labelled **Always Free-eligible**. After the 30-day trial, other
   resources are stopped and deleted.

## 2. Network

*Networking → Virtual cloud networks → Start VCN Wizard → "Create VCN with Internet
Connectivity"*, name `hvac-staging`. Then in the **public subnet's security list**:

| Direction | Source | Port | Why |
|---|---|---|---|
| Ingress | 0.0.0.0/0 | TCP 80 | Let's Encrypt HTTP challenge, redirect to HTTPS |
| Ingress | 0.0.0.0/0 | TCP 443 | API |
| Ingress | 0.0.0.0/0 | UDP 443 | HTTP/3 (optional) |
| Ingress | 0.0.0.0/0 | TCP 22 | **Temporary**: removed in step 4 |

## 3. Create the VM

*Compute → Instances → Create instance*:
- Image: **Canonical Ubuntu 24.04** (aarch64)
- Shape: **Ampere → VM.Standard.A1.Flex**, 2 OCPU, 12 GB (raise to 4 / 24 later if needed)
- Networking: the public subnet above, assign a public IPv4 address
- SSH keys: upload your own public key (for the `ubuntu` user)
- Boot volume: 50 GB
- *Advanced options → Management → Initialization script*: paste
  [`cloud-init.yaml`](cloud-init.yaml)

"Out of host capacity" is common for A1 in London. Retry later, or try another
availability domain / a smaller shape.

After first boot (cloud-init takes ~5 minutes), check it finished:

```bash
ssh ubuntu@<public-ip> 'cloud-init status --long && docker --version && tailscale version'
```

## 4. Tailscale, then close SSH

1. Create a free Tailscale account. In the admin console *Access controls*, add tags:
   ```json
   "tagOwners": { "tag:staging": ["autogroup:admin"], "tag:ci": ["autogroup:admin"] }
   ```
   and allow `tag:ci` to reach `tag:staging` on port 22 (plus your own devices).
2. On the VM: `sudo tailscale up --advertise-tags=tag:staging --hostname=hvac-staging`
   and approve the login link.
3. Check you can reach it over Tailscale: `ssh ubuntu@hvac-staging`.
4. Delete the **TCP 22** ingress rule from the security list. SSH now works only over
   Tailscale. (The OCI Cloud Shell / serial console is the break-glass route.)

## 5. Deploy user and app config

On your PC, create a key used only by GitHub Actions:

```bash
ssh-keygen -t ed25519 -N "" -C github-deploy -f hvac-staging-deploy
```

On the VM:

```bash
sudo install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
echo '<contents of hvac-staging-deploy.pub>' | sudo tee /home/deploy/.ssh/authorized_keys >/dev/null
sudo chown deploy:deploy /home/deploy/.ssh/authorized_keys && sudo chmod 600 /home/deploy/.ssh/authorized_keys
```

Create `/opt/hvac/.env` from [`../staging/.env.example`](../staging/.env.example)
(owner `deploy`, mode `600`). For `SITE_ADDRESS` with no domain yet, use
`api.<ip-with-dashes>.sslip.io`, e.g. `api.203-0-113-7.sslip.io`.

## 6. GitHub settings

*Settings → Environments → New environment* `staging`, then add:

| Kind | Name | Value |
|---|---|---|
| Secret | `STAGING_MIGRATIONS_DATABASE_URL` | Neon **owner** role, direct (non-pooler) host |
| Secret | `STAGING_SSH_KEY` | Contents of the private key `hvac-staging-deploy` |
| Secret | `STAGING_SSH_KNOWN_HOSTS` | Output of `ssh-keyscan hvac-staging` (run on a Tailscale device) |
| Secret | `TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET` | Tailscale OAuth client with the `auth_keys` scope, tag `tag:ci` |
| Variable | `STAGING_TAILNET_HOST` | `hvac-staging` (MagicDNS name) |
| Variable | `STAGING_PUBLIC_URL` | `https://<SITE_ADDRESS>` |

Finally, add the **repository** variable `STAGING_ENABLED=true`. Until then the deploy
workflow is skipped.

Delete the private key file from your PC once it is stored in GitHub.

## 7. First deploy and checks

*Actions → Deploy staging → Run workflow*. Then:

```bash
curl https://<SITE_ADDRESS>/health/ready     # {"status":"ok","database":"ok"}
```

## 8. Monitoring

- *Observability → Alarms*: CPU > 90% for 15 min, memory > 90%, instance not running →
  email topic (Notifications, free).
- UptimeRobot (free) on `https://<SITE_ADDRESS>/health/ready` every 5 minutes.

## Known risks

| Risk | Mitigation |
|---|---|
| **Idle reclamation**: Oracle may reclaim Always Free VMs that stay mostly idle for 7 days | Rebuild with this runbook (~30 min, no data on the VM). Upgrading to Pay-As-You-Go stops reclamation and keeps Always Free resources free, but needs your approval first |
| No A1 capacity in London | Retry; smaller shape |
| Single VM, no SLA | Staging only. Production uses paid hosting ([10_DEPLOYMENT_GUIDE.md](../../docs/10_DEPLOYMENT_GUIDE.md)) |
| Neon free tier sleeps after ~5 min idle | See decision D11 in [02_SYSTEM_ARCHITECTURE.md](../../docs/02_SYSTEM_ARCHITECTURE.md) |
