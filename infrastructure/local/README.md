# Local HTTPS stack (owner's development machine)

Runs the checked-out code at **https://localhost:3443**, next to other local stacks (no host port other than
3443 is published). Not a production set-up.

## Start or update

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-latest.ps1
```

Builds the images from the current checkout and starts them. Every container has `restart: unless-stopped`,
so when Docker Desktop starts, the stack comes back with the version built last. Run the script again after
pulling or changing code. Volumes are never removed.

## Trust the local certificate (once per computer)

Caddy signs the `localhost` certificate with its own local CA, kept in the `caddy_data` volume. Until Windows
trusts that CA, the browser shows a certificate warning, and passkeys (WebAuthn) refuse to work.

```powershell
docker cp secure-ssi-platform-local-https-1:/data/caddy/pki/authorities/local/root.crt "$env:USERPROFILE\caddy-local-root.crt"
```

```powershell
certutil -user -addstore Root "$env:USERPROFILE\caddy-local-root.crt"
```

Windows asks for confirmation; the CA is added for your user only. Restart the browser. To remove it later:
`certmgr.msc` → Trusted Root Certification Authorities → "Caddy Local Authority".

## Stop

```powershell
docker compose -p secure-ssi-platform -f docker-compose.yml -f infrastructure/local/docker-compose.local-https.yml --profile biometric stop
```

Use `stop`, never `down -v`.
