# Legacy-account migration and TOTP key rotation: acceptance test guide

Scope: prove on **synthetic or copied data** that the organization migration and the MFA factor key rotation
work forward and backward. Never run `--write` against a production database as part of this test.

## 1. Automated rehearsal (already passing)

`audit/existing-system-verification/evidence/scripts/wp33_migration_rehearsal.py` copies the isolated
`secure_identity` database read-only (mongodump) into a throw-away `mongo:7` container on an internal network,
then runs every check there and removes the container. Latest result: **19/19 pass**
(`evidence/wp33_migration_totp_rehearsal.json` in the WP-33 delivery folder).

| Part | Checks |
|---|---|
| Organization migration | plan; refusal without snapshot; refusal with mistyped `--confirm-database`; refusal of an unreviewed plan; apply; fingerprint after apply; rollback; second rollback is a no-op |
| TOTP key rotation | status; dry-run rewrap writes nothing; wrong key refused; rewrap to key id 2; old key alone no longer opens; journal holds no key material; rollback restores key id 1 |

Re-run it (isolated stack up):

```powershell
python audit/existing-system-verification/evidence/scripts/wp33_migration_rehearsal.py <folder holding audit.env> <results.json>
```

## 2. Owner acceptance steps (manual, on a copy)

| # | Step | Command / action | Pass when |
|---|---|---|---|
| 2.1 | Back up the source DB | `/admin/backups` → create backup, or `mongodump` to a private folder | Backup id noted |
| 2.2 | Make the plan | `python -m app.tools.organization_migration_plan > plan.json` (env `IDENTITY_MONGO_DATABASE` = the copy) | Every legacy issuer/verifier listed with a proposed organization |
| 2.3 | Review the plan | Set `organizationType`, `orgAdmin`, and `approvedForApply: true` per entry; owner signs the review | Reviewed file saved next to the backup |
| 2.4 | Dry run | `organization_migration_apply apply --database <copy> --confirm-database <copy> --plan reviewed.json --snapshot <file>` (no `--write`) | Shows the planned changes, writes nothing |
| 2.5 | Apply on the copy | same with `--write` | Batch id printed; users can sign in and see their organization workspace |
| 2.6 | Check | `organization_migration_apply fingerprint …`; sign in as one migrated issuer and one verifier | Issue and verify work through the organization |
| 2.7 | Roll back on the copy | `organization_migration_apply rollback --batch <id> --database <copy> --confirm-database <copy> --write` | Fingerprint equals the pre-apply one |
| 2.8 | TOTP rotation on the copy | New `IDENTITY_MFA_FACTOR_KEY_BASE64` + key id 2, old key in `IDENTITY_MFA_FACTOR_PREVIOUS_KEYS`, restart, `mfa_key_rotation status` then `rewrap --database <copy> --confirm-database <copy> --journal <file>` (dry run, then `--write`) | All sealed values under key id 2; a test user still signs in with their authenticator |
| 2.9 | TOTP rollback | `mfa_key_rotation rollback --database <copy> --confirm-database <copy> --journal <file> --write` | Values back under key id 1; sign-in still works |

## 3. Owner's working database: open decision

A migration batch was applied to the owner's working database earlier with the owner's approval (university +
issuer administrator). The final master prompt says no real migration in this phase. The owner decides whether to
keep it or roll it back with the same rollback command (batch id kept in the private WP-33 evidence). Nothing is
rolled back without that decision.

## 4. Never

Run `--write` without a fresh backup; skip the dry run; edit the plan after approval without re-review; delete the
journal while the previous key is still needed.
