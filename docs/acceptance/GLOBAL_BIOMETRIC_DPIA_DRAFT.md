# Biometric face check: data protection impact assessment (draft)

Status: **engineering draft for counsel and the data protection officer.** It follows the structure of GDPR
Art. 35(7) so it can be reused for UK GDPR, KVKK, LGPD (RIPD) and PIPL (PIA). It is not approved. Legal bases,
retention periods and the residual-risk decision belong to counsel and the owner. Jurisdiction notes:
`GLOBAL_LEGAL_COMPLIANCE_MATRIX.md`.

## 1. Description of the processing

**Purpose.** Shorten the waiting period of a guardian-approved wallet recovery when the holder proves, with a
one-to-one face check, that they are the person who enrolled. Nothing else: not sign-in, not identification of
anyone, not marketing, not model training.

**Data flow** (verified in code, 2026-12-10):

```
Holder's browser (camera)                          Server side
─────────────────────────                          ───────────
1. Holder opens Wallet → Recovery and security
2. Reads consent text, ticks explicit consent ──►  identity: step-up (authenticator / passkey) for the action
3. Server issues a single-use challenge      ◄──   biometric-service: random order of 4 head poses, expires
4. Camera captures up to 4 JPEG frames       ──►   api-gateway ──► biometric-service (memory only)
                                                    - YuNet face detection (one face, size, light checks)
                                                    - pose check per step (liveness)
                                                    - SFace 128-d template, consistency across frames
                                                    - frames discarded after the request
5. Enrolment: template sealed AES-256-GCM, AAD = user|version|model ──► biometric MongoDB
   Consent event (text version + SHA-256 + time) ──► biometric MongoDB
6. Recovery: guardians approve; holder does the same capture; template compared 1:1 with the stored one
7. Pass ⇒ signed single-use ticket ──► recovery-service removes the extra wait. Fail/skip/outage ⇒ longer wait,
   guardians still decide. Nothing is ever approved by the face check alone.
8. Withdrawal (Security settings) ⇒ template deleted at once; unused templates deleted after 730 days.
```

**Recipients.** None outside the platform. Biometric data never reaches the fraud service, the security
assistant, analytics or logs (log lines carry result codes and score buckets only).

**Systems.** biometric-service (Python, OpenCV YuNet 2023mar + SFace 2021dec, model SHA-256 pinned and checked at
build and start), its own MongoDB database and credentials, api-gateway, recovery-service.

## 2. Necessity and proportionality

| Question | Answer |
|---|---|
| Is a less intrusive way available? | Yes, and it stays: guardian approval plus a time lock. The face check only shortens the wait. |
| Is it optional? | Yes. Refusing or withdrawing consent changes nothing except the waiting time. |
| Minimisation | 4 frames max, never stored; template of 128 numbers; no image, no age/gender/emotion inference. |
| Accuracy | Thresholds are configurable (`BIOMETRIC_MATCH_THRESHOLD` 0.363 default). No demographic accuracy study has been done; this is an open risk (R4). |
| Storage limitation | Withdrawal deletes immediately; 730-day unused purge; consent record retention: counsel to set. |
| Transparency | Consent text in TR and EN before capture; it currently cites KVKK only (see §7). |
| Data-subject rights | Access (status endpoint), erasure (withdrawal), objection (do not enrol). Portability of a template is not meaningful; counsel to confirm. |

## 3. Risks to individuals

| # | Risk | Likelihood (before) | Severity | Measures in place | Residual |
|---|---|---|---|---|---|
| R1 | Template theft from the database | Low | High (biometrics cannot be changed) | AES-256-GCM, key outside the DB, AAD binding, own DB principal, network isolation | Low–medium; key management depends on KMS choice (BLOCKED_EXTERNAL) |
| R2 | Spoofing with a photo, screen or mask (presentation attack) | Medium | Medium (only shortens a wait; guardians still approve) | Random 4-pose active liveness, single-use challenge, server-side decision, rate limit | **Unknown** until an ISO/IEC 30107-3 evaluation (PAD lab) |
| R3 | Function creep (use for sign-in or identification) | Low | High | Separate service and DB; API only supports 1:1 for the caller's own recovery; code review | Low |
| R4 | Unequal accuracy across groups (false rejections) | Unknown | Low–medium (longer wait, not lock-out) | Failure never locks out; alternative path always available | Unknown until a demographic evaluation |
| R5 | Coerced consent (employer, family) | Low | Medium | Optional; no service is withheld | Low |
| R6 | Children enrolling | Unknown | Medium | **None yet** — no age gate | Medium → needs owner decision |
| R7 | Cross-border transfer by a hosting provider | Depends on deployment | Medium | Self-hosted today | To assess when hosting is chosen |
| R8 | Breach not noticed | Low | High | Audit chain, security telemetry, incident dashboard | Low–medium; alerting to a human depends on production monitoring setup |

## 4. Measures still needed before production

1. Independent PAD evaluation (ISO/IEC 30107-3) → `PAD_LAB_HANDOVER_PACKAGE.md`.
2. Real-device, real-face acceptance test by the owner → `FINAL_BIOMETRIC_ACCEPTANCE_TEST_GUIDE.md`.
3. Jurisdiction-neutral consent and notice text (§7) and per-market notices, approved by counsel.
4. Age gate or minimum age for biometric enrolment (owner + counsel).
5. Decision on central vs. on-device template storage (EDPB Opinion 11/2024).
6. Production key management for `BIOMETRIC_TEMPLATE_KEY` (KMS/HSM).
7. Set `BIOMETRIC_DPIA_REFERENCE` and `BIOMETRIC_PAD_EVALUATION_REFERENCE` only after 1–3 are signed off.

## 5. Retention and deletion policy (draft text for a public page)

- Camera frames: not stored; deleted when the check request ends.
- Face template: kept until you withdraw consent, close the account, or it is unused for 2 years, whichever
  comes first; then deleted. Backups that contain it expire within the backup retention period
  (`IDENTITY_PLATFORM_BACKUP_RETENTION_SECONDS`, 7 days in the test stack) — counsel to confirm this is acceptable.
- Consent record: kept as long as needed to prove consent (proposed: template lifetime + limitation period set by
  counsel), then deleted.
- Recovery check result: kept with the recovery case under the audit retention rules.
- Illinois: this policy must be public and the template destroyed at the latest within 3 years of the last
  interaction (BIPA §15(a)); 2 years unused already meets that.

## 6. Processing and sub-processor inventory

| Activity | Controller / processor | System | Location | Notes |
|---|---|---|---|---|
| Face check enrolment and verification | Platform operator (controller) | biometric-service, own MongoDB | Operator's hosting (not chosen) | Self-hosted, no third party today |
| Account, wallet, credentials | Platform operator | identity-service, MongoDB | Same | |
| Recovery | Platform operator | recovery-service | Same | Guardians see request status only, no biometric data |
| Security telemetry and fraud signals | Platform operator | fraud-service, intel DB | Same | Pseudonymised; no biometric data |
| E-mail | Future processor (SMTP provider) | — | Not chosen | Add when chosen; no biometric data |
| Key management | Future processor (KMS/HSM provider) | — | Not chosen | Holds template and signing keys |
| Hosting | Future processor | — | Not chosen | Determines transfer analysis |

## 7. Proposed jurisdiction-neutral consent text (for counsel)

> **Face check for account recovery (optional).** If you turn this on, your camera takes up to four pictures
> while you follow on-screen head movements. Our server turns them into a face template (a list of 128 numbers
> that cannot be turned back into a picture), stores it encrypted, and deletes the pictures straight away. We use
> the template for one thing only: to check that you are the person behind a recovery request for this wallet.
> It never approves anything on its own; your guardians must still approve. It is not used to identify you
> anywhere else, not shared, and not used to train any model. You can say no, and you can withdraw at any time in
> Security settings; the template is then deleted at once. Unused templates are deleted after two years.
> Face templates are sensitive (special category) personal data in many countries. [Market-specific notice and
> legal basis here.] [Contact of the data protection officer here.]

Changing the text changes its SHA-256; enrolled users will be asked to consent again (already implemented).

## 8. Sign-off (to be completed by people, not by the engineering team)

| Role | Name | Decision | Date |
|---|---|---|---|
| Data protection officer / counsel | | | |
| Product owner | | | |
| Security lead | | | |
