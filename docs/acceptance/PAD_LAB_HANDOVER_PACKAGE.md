# PAD laboratory handover package (ISO/IEC 30107-3)

Status: **not evaluated.** The face check has had no independent presentation attack detection (PAD) evaluation
and must not be described as ISO/IEC 30107-3 tested, certified or compliant until a lab report exists. This
package is what a lab needs to start.

## 1. Target of evaluation (TOE)

| Item | Value |
|---|---|
| Component | `services/biometric-service` (commit on `besna-dev`; give the lab the exact hash at hand-over) |
| Capture | Browser `getUserMedia`, JPEG frames, max. 4 per attempt, sent over HTTPS through the API gateway |
| Face detector | OpenCV Zoo YuNet `face_detection_yunet_2023mar.onnx`, SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| Recogniser | OpenCV Zoo SFace `face_recognition_sface_2021dec.onnx`, SHA-256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` |
| Model id | `yunet-2023mar+sface-2021dec` (bound into every stored template) |
| PAD method | Active challenge–response: CENTRE, then three different head movements in a random order (24 orders), single-use, short-lived challenge; pose estimated from YuNet landmarks; identity consistency across all frames |
| Decision | Server side only; the result is a signed single-use ticket |
| Thresholds (defaults) | match 0.363 (cosine), consistency 0.30, turn 0.22, centre 0.12, pitch 0.12 — all set by environment variables |
| Use | Only shortens the waiting period of a guardian-approved recovery; never approves on its own |

There is **no passive PAD** (texture, depth, rPPG) and no injection-attack detection beyond TLS and the
single-use challenge. These are known limitations, listed for the lab, not hidden.

## 2. What we ask the lab to measure

- APCER per presentation attack instrument (PAI) species and BPCER, at the default thresholds and at two
  stricter settings (ISO/IEC 30107-3 reporting).
- Attack potential level reached (e.g. per ISO/IEC 30107-3 / FIDO biometric requirements), to be agreed.
- Injection attacks (virtual camera, replayed frames sent directly to the API) as a separate track, since the
  capture runs in a browser.
- Bona fide performance across demographic groups (supports DPIA risk R4).

Attack classes in scope, at the level of description a lab plan needs: printed photographs, photos and videos
shown on screens, paper and rigid masks, and digitally injected video streams. Lab staff choose the instruments.

## 3. Test environment the platform provides

- A dedicated isolated stack (same Compose file, own project, ports, network and volumes), HTTPS origin set with
  `audit/existing-system-verification/evidence/scripts/wp33_phone_origin.sh`.
- Synthetic test accounts created by `seed_users.py`; the lab's bona fide subjects enrol their own faces with
  explicit consent and delete them at the end (withdrawal endpoint), witnessed.
- Logs: result code and score bucket per attempt from biometric-service; no images are kept by the platform.
  The lab records its own video of each presentation.
- Rate limits can be raised for the lab stack only through environment variables; the change is recorded in the
  lab report.

## 4. Known results to date (internal, not a PAD evaluation)

- Automated end-to-end face flow: 43/43 checks (synthetic frames), `evidence/wp33_face_e2e_results.json`.
- Web contract test: 68 checks for error states (no camera, permission denied, multiple faces, low light, network
  and model errors).
- No real-face or real-attack testing has been done.

## 5. Report template (to be filled by the lab)

| Field | Value |
|---|---|
| Lab, accreditation | |
| TOE version (commit, model hashes) | |
| Standard / edition | ISO/IEC 30107-3:____ |
| PAI species tested | |
| Subjects (number, demographics) | |
| APCER per PAI species | |
| BPCER | |
| Attack potential | |
| Injection attack results | |
| Findings and recommendations | |
| Date, signature | |

Once a report exists, its reference goes into `BIOMETRIC_PAD_EVALUATION_REFERENCE`; the production biometric
service will not start without it.
