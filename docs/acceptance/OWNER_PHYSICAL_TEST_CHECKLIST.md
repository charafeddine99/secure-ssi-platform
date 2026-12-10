# Owner physical test checklist

These tests need a person, a real camera and a real phone. They have **not** been done by the engineering team
and must not be reported as done until the owner has run them and kept the evidence.

| # | Test | Guide | Time | Status |
|---|---|---|---|---|
| P1 | Face enrolment, failure messages, recovery shortcut, withdrawal | `FINAL_BIOMETRIC_ACCEPTANCE_TEST_GUIDE.md` | ~45 min | OWNER_PHYSICAL_TEST |
| P2 | QR issuance and cross-device presentation, relay warnings | `FINAL_QR_PHYSICAL_TEST_GUIDE.md` | ~40 min | OWNER_PHYSICAL_TEST |
| P3 | Migration and TOTP rotation on a copy | `FINAL_MIGRATION_ACCEPTANCE_TEST_GUIDE.md` §2 | ~30 min | OWNER_APPROVAL (optional; automated rehearsal passes) |

## 1. Start the isolated test stack

Docker Desktop running. From the repository root, with the private scratch folder that holds `audit.env`
(`<SP>` below; never commit it):

```powershell
docker compose -p audit-20261121 --env-file <SP>/audit/audit.env -f docker-compose.yml -f audit/existing-system-verification/evidence/scripts/wp31.override.yml --profile biometric up -d
```

Wait until every container is healthy:

```powershell
docker ps --filter "name=audit-20261121" --format "{{.Names}} {{.Status}}"
```

Laptop browser: `http://localhost:29300` (camera works on localhost without HTTPS).

## 2. Make it reachable from the phone over HTTPS

Phones only give the camera to HTTPS pages, and the QR links must point at a public HTTPS address.

1. Start a tunnel to the web port 29300 with a tool you trust (for example `cloudflared tunnel --url http://localhost:29300`).
   Note the `https://…` address it prints. Do not use a tunnel that injects ads or interstitials.
2. Point the stack at it (recreates only identity-service and api-gateway; data stays):
   ```powershell
   bash audit/existing-system-verification/evidence/scripts/wp33_phone_origin.sh <SP> https://<tunnel host>
   ```
3. Open `https://<tunnel host>` on the phone. Sign in with the synthetic test accounts.
4. When finished, put the stack back and stop the tunnel:
   ```powershell
   bash audit/existing-system-verification/evidence/scripts/wp33_phone_origin.sh <SP> reset
   ```

Anyone who knows the tunnel address can reach the test stack while it runs. Use only synthetic accounts, stop the
tunnel right after the test, and never point a tunnel at the owner's working stack.

## 3. Evidence

`Downloads\secure-ssi-physical-tests\{face,qr,migration}\` — screenshots named by step, plus a short
`NOTES.txt` per folder: date, device and browser versions, pass/fail per step, exact text of anything unexpected.
Send Claude the folder path afterwards; results are added to the final report as OWNER_VERIFIED with the date.

## 4. Stop

```powershell
docker compose -p audit-20261121 --env-file <SP>/audit/audit.env -f docker-compose.yml -f audit/existing-system-verification/evidence/scripts/wp31.override.yml --profile biometric stop
```

Use `stop`, never `down -v` (that would delete the test volumes).
