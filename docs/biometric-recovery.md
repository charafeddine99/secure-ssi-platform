# Face check for account recovery

Status: implemented behind `BIOMETRIC_ENABLED` (default `false`). **Not enabled in production**: the service refuses to
start in production mode until a KVKK legal review (DPIA) and an independent presentation-attack-detection (PAD)
evaluation are referenced in its configuration. See "Release gate".

## What it is for

One product flow only: **guardian-based account recovery**. A user may enroll their face, with explicit consent, and turn
on "face check" in their recovery policy. When a recovery request is later made for that wallet:

| Face check result | Effect |
|---|---|
| Passed (live, matching face) | The policy time-lock applies unchanged. |
| Not done, failed or unavailable | The time-lock is extended by `RECOVERY_FACE_UNVERIFIED_EXTRA_SECONDS` (default 72 h). |

The face check **never** replaces guardian approvals, never approves anything on its own, never rejects or locks a
request, and never lowers the time-lock below the policy value. A user whose camera fails, whose face no longer matches
or who withdraws consent still recovers through guardians; they wait longer, which gives the real owner more time to
notice and cancel an attack. Passkeys and the authenticator app remain the sign-in and step-up factors.

Turning face check **off** in the recovery policy is a weakening change and goes through the existing delayed
policy-change mechanism, so an attacker with a session cannot switch it off just before starting a recovery.
Deleting the face template (consent withdrawal) is immediate, as KVKK requires; with the policy still on, the request
simply takes the longer path.

## Components

* `services/biometric-service` — separate service and database (`secure_biometric`, own MongoDB user), so special-category
  data is segregated from identity and recovery data. Compose profile `biometric`; not started by default.
  * Detection: OpenCV YuNet (`face_detection_yunet_2023mar.onnx`, MIT, SHA-256 `8f2383e4…2552fa4`).
  * Recognition: OpenCV SFace (`face_recognition_sface_2021dec.onnx`, Apache-2.0, SHA-256 `0ba9fbfa…7c34e79`),
    128-d embedding, cosine similarity. Both files are fetched at image build and checked; startup re-checks the hash
    and refuses to serve if a model is missing or altered (`MODEL_INTEGRITY_FAILED`).
  * Liveness (active challenge): the server issues a single-use challenge (random order of head poses, 90 s TTL); the
    client captures one frame per step; the server checks each frame for exactly one face, size, brightness and
    sharpness, the head pose asked for, and that every frame shows the same person.
* `services/recovery-service` — policy flag `faceCheckRequired`, per-request `faceCheck` state, endpoint that accepts a
  signed, single-use, request-bound result ticket from the biometric service.
* `apps/web` — Security settings card (consent, enrollment, deletion), recovery policy toggle, "Confirm with your face"
  step on a recovery request. The on-device MediaPipe model is used only to guide capture (auto-capture when the pose is
  right); if it cannot load, the user captures manually and the server still decides.

## Data handling (KVKK Art. 6 special category)

* Legal basis: explicit consent (`açık rıza`) recorded with the consent text version and its SHA-256, timestamp and user.
  Consent is optional and refusing it changes nothing except the recovery wait.
* Frames: sent once over TLS, decoded in memory, never written to disk, logs or the database; dropped after the request.
* Stored: one SFace template per user, AES-256-GCM encrypted with `BIOMETRIC_TEMPLATE_KEY` (associated data binds user,
  template version and model id), plus enrollment time and quality numbers. No image, no landmarks.
* Retention: deleted at once on withdrawal or account deletion; templates unused for `BIOMETRIC_RETENTION_DAYS`
  (default 730) are purged.
* Audit events carry no biometric values (result code and score bucket only).

## Security properties and limits

* The server never trusts a browser result: matching and liveness run server-side on the captured frames.
* Result tickets: HS256, audience `secure-ssi-recovery`, bound to user, recovery request and purpose, 10 min lifetime,
  single use (`jti` consumed by the recovery service).
* Attempt limits: 5 verification attempts per recovery request, 10 per user per day; enrollment 5 per day.
* **Not certified PAD.** The active challenge stops printed photos and static screens, not a replayed or real-time
  deepfake video that follows the prompts, a 3-D mask or a virtual camera (injection). No APCER/BPCER figure exists
  until an independent ISO/IEC 30107-3 evaluation. This is why the result only shortens a wait and never grants access.
* SFace's published accuracy (LFW ≈ 99.4 %) is not a measurement on this population; the match threshold
  (`BIOMETRIC_MATCH_THRESHOLD`, default 0.363 cosine, OpenCV's recommended value) must be calibrated before release.

## Release gate

`BIOMETRIC_ENVIRONMENT=production` with `BIOMETRIC_ENABLED=true` refuses to start unless `BIOMETRIC_DPIA_REFERENCE` and
`BIOMETRIC_PAD_EVALUATION_REFERENCE` are set. Both are owner/legal deliverables:

1. KVKK review: DPIA, aydınlatma metni, açık rıza text, VERBİS entry, retention policy, DPO sign-off.
2. Independent PAD evaluation (ISO/IEC 30107-3 level 1 at minimum) and threshold calibration with a representative,
   consented test population, including demographic error-rate comparison.
3. Real-device acceptance on the supported browser/device list.
