# Disaster recovery runbook

Status: the backup, restore and two-person approval code is implemented and drilled on the **same physical host**
with synthetic data. Off-site copies, immutability and point-in-time recovery are reported `NOT_CONFIGURED` until
the owner provides them (`FINAL_PRODUCTION_INFRASTRUCTURE_CHECKLIST.md` I-6, I-7). A same-host drill is not
host-loss evidence.

## 1. What is backed up

One coordinated platform backup covers the `identity`, `ledger` (revocation / audit anchor) and `recovery`
databases, encrypted (AES-256-GCM, key from `IDENTITY_PLATFORM_BACKUP_*`, KMS in production) with a signed manifest.
Created from `/admin/backups` (administrator + step-up) or on the automatic schedule.

## 2. Targets (to be agreed by the owner)

| Measure | Drill result (synthetic, same host) | Proposed production target |
|---|---|---|
| Backup time | ~0.1 s for ~58 KB | Scales with data; measure on staging |
| Restore time (RTO, data) | ~10 s | ≤ 1 h |
| Application start on restored data | ~47 s | included in RTO |
| Data loss (RPO) | Time since last backup | ≤ 15 min with PITR; ≤ 24 h without |

## 3. Scenarios and steps

### 3.1 One service container fails
Restart the container (`docker compose … up -d <service>`); data volumes are untouched. No restore.

### 3.2 Database corrupted or wrongly changed
1. Stop writes: put the gateway in maintenance (stop `api-gateway`), keep the DB running.
2. Pick the newest backup **before** the damage; verify it (`/admin/backups` → Verify). A corrupted archive is
   refused before anything is written.
3. Restore into a **new** `restore_drill_*` database first: a second administrator approves the restore
   operation (dual control; one person cannot approve their own), then
   `python -m app.tools.platform_restore_drill <backup-id>`.
4. Compare with the damaged DB; decide with the owner what to keep. Restoring over production loses everything
   after the backup — write that loss down before doing it.
5. Switch the services to the restored DB, start the gateway, run the smoke checks (`RUNBOOK.md` §2.5).
6. Everyone signs in again: sessions issued before the restore are rejected by design.
7. Verify the audit chain against the published checkpoints (`audit_checkpoint verify`); events after the backup
   show as `TRUNCATED` — record them.

### 3.3 Host lost
Needs the off-site copy (I-7) and a new host. Build the stack from the release commit, restore from the off-site
copy as in 3.2 steps 3–7. Not drilled yet (no off-site target).

### 3.4 Key loss
- Backup encryption key lost → backups cannot be opened. Keep it in the KMS with its own backup policy.
- MFA factor key lost → TOTP secrets cannot be opened; affected users re-enrol through recovery.
- Issuer signing key lost → existing credentials still verify with the published key; rotate and re-issue.

## 4. Drill schedule

Monthly on an isolated database; after every release; after any change to backup settings. Record date, backup
id, RTO, RPO, result. The isolated-stack drill script is
`audit/existing-system-verification/evidence/scripts/wp31_dr.mjs` (separate Compose project, own volumes).

## 5. Never
`docker compose down -v`, deleting or moving existing backup files during a drill, restoring over production
without a written decision, or skipping the second administrator.
