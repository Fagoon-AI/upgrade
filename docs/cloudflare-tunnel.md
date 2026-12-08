# Put Upgrade online for free with Cloudflare Tunnel

Upgrade runs on your own machine (`fagoon up`). A free
[Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/) gives it a public
HTTPS address without opening ports on your router. You don't need a Cloudflare
paid plan.

Upgrade is online only while the machine running `fagoon up` and `cloudflared`
is on.

## How it works

The tunnel only points at the frontend on port **3000**. The frontend forwards
API calls (`/api/v1/*`), the research WebSocket (`/api/v1/ws`) and generated
files (`/outputs/*`) to the backend on port 8000. Port 8000 never needs to be
public.

```
browser ──HTTPS──▶ Cloudflare ──tunnel──▶ cloudflared ──▶ localhost:3000 (frontend) ──▶ localhost:8000 (backend)
```

## 1. Secure the admin account first

Every install creates a default admin account, `admin@fagoon.ai`, with the password
`adminpassword123`. **Change it before you put Upgrade online.** Anyone who finds
your address could otherwise log in and use your API keys.

Upgrade has no "change password" screen yet, so set it in the database. With
`fagoon up` running, find the database container (it ends in `-db-1`, not the
`evolution-db` one):

```bash
docker ps --format '{{.Names}}' | grep -- '-db-1$' | grep -v evolution
```

Then set a new password. Replace `DB_CONTAINER` and `YOUR-NEW-PASSWORD`:

```bash
docker exec -i DB_CONTAINER psql -U fagoon -d fagoon -c "CREATE EXTENSION IF NOT EXISTS pgcrypto; UPDATE users SET password_hash = crypt('YOUR-NEW-PASSWORD', gen_salt('bf', 12)) WHERE email = 'admin@fagoon.ai';"
```

It should print `UPDATE 1`. Log in again with the new password.

## 2. Install cloudflared

Install `cloudflared` from
[Cloudflare's downloads page](https://developers.cloudflare.com/tunnel/downloads/)
(for example `brew install cloudflared` on macOS, or `winget install --id Cloudflare.cloudflared` on Windows).

## 3a. Quick test: a temporary address, no account or domain needed

```bash
cloudflared tunnel --url http://localhost:3000 --allowed-mail you@example.com
```

`cloudflared` prints a `https://….trycloudflare.com` address. With
`--allowed-mail`, visitors must enter a one-time PIN sent to that email before
they reach Upgrade. You can list several addresses separated by commas, or allow
a whole domain with `'*@example.com'`. Leave the flag out only if you really want
anyone with the link to reach the login page.

The address changes every time, and it stops working when you stop
`cloudflared`. Cloudflare describes quick tunnels as being for testing.

## 3b. Permanent address on your own domain

You need a domain that uses Cloudflare for DNS (it can be on the free plan).

```bash
cloudflared tunnel login
```

```bash
cloudflared tunnel create upgrade
```

That prints the tunnel's UUID and writes a credentials file to
`~/.cloudflared/<UUID>.json`. Create `~/.cloudflared/config.yml`:

```yml
tunnel: <UUID>
credentials-file: /home/<you>/.cloudflared/<UUID>.json

ingress:
  - hostname: upgrade.example.com
    service: http://localhost:3000
  - service: http_status:404
```

Point your hostname at the tunnel, check the config, and start it:

```bash
cloudflared tunnel route dns upgrade upgrade.example.com
```

```bash
cloudflared tunnel ingress validate
```

```bash
cloudflared tunnel run upgrade
```

To start it automatically at boot, install it as a service. See
[Run as a service](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/as-a-service/).

### Recommended: put Cloudflare Access in front

To decide who can reach the address at all, add a Cloudflare Access application
for it. In the Cloudflare dashboard, go to **Zero Trust** > **Access controls** >
**Applications** > **Create new application** > **Self-hosted and private**, add
your hostname, and create an **Allow** policy (for example, your own email address).
See [Self-hosted public application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/).

## Troubleshooting

- **Login works locally but not through the tunnel.** Leave `ENV` at its default
  (`development`). If you set `ENV=production`, the login cookie is scoped to
  `COOKIE_DOMAIN_1`, which must then match your hostname (for example
  `upgrade.example.com`).
- **Error 1016 in the browser.** The DNS record exists but `cloudflared` isn't running.
- **502 from Cloudflare.** `cloudflared` is running but Upgrade isn't: check `fagoon status`.
