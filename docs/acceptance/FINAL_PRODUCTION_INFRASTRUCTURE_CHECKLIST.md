# Production infrastructure checklist (owner)

Nothing here exists yet. The platform is **not** production-ready until every row is done and
`python -m app.tools.production_preflight` returns `READY` against the real configuration. The deployment order
is in [`infrastructure/production/RUNBOOK.md`](../../infrastructure/production/RUNBOOK.md); disaster recovery in
[`DISASTER_RECOVERY_RUNBOOK.md`](DISASTER_RECOVERY_RUNBOOK.md).

| # | Item | Owner provides | How the platform checks it | Preflight item |
|---|---|---|---|---|
| I-1 | Domain and TLS certificate in front of the gateway | Domain, reverse proxy, certificate with auto-renewal | `python -m app.tools.tls_check https://<domain>` (PASS, ≥ 30 days left); HSTS header | `tls-certificate` |
| I-2 | Secret manager | Vault / cloud secret manager; every secret generated separately | Preflight rejects placeholders, short and reused secrets | `secret-manager` |
| I-3 | KMS/HSM for issuer, status-list, request-object and backup keys | Provider account, key ids, network path, IAM limited to sign/verify | Preflight `KMS/HSM`; a signing round-trip on staging | `kms-reachable` |
| I-4 | SMTP provider | Account, verified sender domain (SPF, DKIM, DMARC) | `tls_check smtp://<host>:587`; one test message to an owner mailbox on staging | `smtp-sender-verified` |
| I-5 | MongoDB with TLS, auth, separate users (app, ledger, backup reader) | Managed DB or own replica set | Preflight `MongoDB` (TLS required, distinct passwords) | — |
| I-6 | Point-in-time recovery | Replica set with oplog-based PITR or managed PITR | Restore to a timestamp on a scratch DB, recorded | `point-in-time-recovery` |
| I-7 | Off-site, immutable backup copy | Object storage with versioning / object lock, separate credentials | Copy and restore from off-site on a scratch DB | `offsite-backup` |
| I-8 | Restore drill for the release | — | `python -m app.tools.platform_restore_drill <backup-id>` exits 0; RPO/RTO recorded | `restore-drill` |
| I-9 | Redis with password, not exposed | — | Preflight `Throttling` | — |
| I-10 | Image pinning | MongoDB/Redis by digest in a private overlay | Preflight `Docker` warning gone | — |
| I-11 | Audit checkpoint store outside the DB volume | Write-once location (separate bucket or host) | `python -m app.tools.audit_checkpoint publish/verify` | — |
| I-12 | Monitoring and alerting | Uptime checks, log shipping, disk and certificate expiry alerts | Owner dashboard | — |
| I-13 | Legacy account migration reviewed | Signed plan | `organization_migration_apply` dry run on a copy | `legacy-migration` |
| I-14 | Biometric release gate (only if the face check is switched on) | DPIA reference, PAD lab report reference, legal review | Service refuses to start in `BIOMETRIC_ENVIRONMENT=production` without them | — |
| I-15 | Security assistant | Stays off (`SECURITY_ASSISTANT_PROVIDER=none`) per owner decision C | Preflight / fraud-service config | — |
| I-16 | Independent pentest | Tester contract, staging window | `INDEPENDENT_PENTEST_HANDOVER_PACKAGE.md` | — |
| I-17 | Legal review | Lawyer for each target jurisdiction | `GLOBAL_LEGAL_COMPLIANCE_MATRIX.md`, `GLOBAL_BIOMETRIC_DPIA_DRAFT.md` | — |

Mark each row with the date, the person and the evidence location. A row confirmed on the preflight command line
(`--confirm <item>`) is recorded as "confirmed by the operator, not measured"; attach the evidence anyway.
