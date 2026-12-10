# Face check: physical acceptance test guide (owner)

Who: the owner, with their own face, on a real laptop camera and a real phone. Nobody else's face. The engineering
team has **not** done a real-face test; the automated runs used synthetic frames only.

Where: the isolated test stack `audit-20261121`, never the owner's working stack or production.

## 0. Before you start (10 minutes)

| Step | Do | Expected |
|---|---|---|
| 0.1 | Start Docker Desktop and the isolated stack with the biometric profile (command in `OWNER_PHYSICAL_TEST_CHECKLIST.md` §1) | `docker ps` shows `audit-20261121-biometric-service-1 (healthy)` |
| 0.2 | **Laptop test:** open `http://localhost:29300` in Chrome, Edge, Firefox or Safari (localhost counts as a secure context, so the camera works without HTTPS). The browser pane inside the Claude app blocks cameras; do not use it. | Sign-in page |
| 0.3 | **Phone test:** start an HTTPS tunnel and point the stack at it (`OWNER_PHYSICAL_TEST_CHECKLIST.md` §2). Open the `https://…` address on the phone. | Sign-in page over HTTPS, padlock shown |
| 0.4 | Create a test holder account for yourself (Register) or ask Claude for a synthetic one; set up an authenticator app (Wallet → Recovery and security → Authenticator) | Authenticator shows "active" |
| 0.5 | Start a screen recording or be ready to take screenshots | — |

Evidence folder: put every screenshot and note in `Downloads\secure-ssi-physical-tests\face\` named
`F-<step>-<device>.png` (for example `F-1.4-phone.png`).

## 1. Enrolment

| # | Page / action | You should see | If it fails, the expected message | Evidence |
|---|---|---|---|---|
| 1.1 | Wallet → **Recovery and security** (`/wallet/security`) | Card "Face check for recovery", "Optional. Shortens the wait after your guardians approve a recovery. It never approves anything by itself." | "Not available" with a reason, if the service is off | Screenshot |
| 1.2 | Click **Set up face check** | Dialog "Explicit consent for the face check" with the full text | — | Screenshot of the text |
| 1.3 | Leave the box unticked | **I consent, continue** is disabled | — | Screenshot |
| 1.4 | Tick "I have read this and give my explicit consent.", click **I consent, continue** | The browser asks for the camera | — | Screenshot |
| 1.5 | Allow the camera; follow the instructions in normal room light (centre, then three head movements in a random order) | Mirrored preview "Camera preview (mirrored)", one instruction at a time | Liveness failure names the step that failed; you can retry | Screenshot |
| 1.6 | After the last picture: confirm with your authenticator code or passkey (step-up). Do it promptly; the challenge is short-lived | Toast "Face check is set up." | Wrong code: "The authenticator code is invalid."; nothing stored | Screenshot |
| 1.7 | Reload the page | Card shows enrolled, with **Delete and withdraw consent** | — | Screenshot |

## 2. Camera and environment problems (each one: expected message, no account change)

| # | Do | Expected message |
|---|---|---|
| 2.1 | Block the camera in the site settings, then **Set up face check** again (use a second test account or withdraw first) | "Camera access was blocked. Allow the camera for this site in your browser's site settings, then try again." |
| 2.2 | Laptop without a camera, or disable it in Device Manager | "No camera was found. Connect a camera, or continue without the face check." |
| 2.3 | Open the camera in another app (Teams, Zoom, Camera app), then start the check | "The camera is being used by another app. Close that app, then try again." |
| 2.4 | Phone over plain `http://` with a LAN IP (not the tunnel) | "The camera is only available on a secure (HTTPS) connection. Open the site over HTTPS." |
| 2.5 | Dark room (lights off, screen only) | "It is too dark. Face a window or turn on a light." |
| 2.6 | Strong light straight into the camera | "It is too bright. Move away from the light source." |
| 2.7 | A second person in the picture | "More than one face was in the picture. Make sure only you are in view." |
| 2.8 | Do the head movements in the wrong order or not at all | Liveness failure for that step; nothing stored |
| 2.9 | Turn Wi-Fi off just before the last picture | "The connection was lost before the server answered. Nothing was saved; try again." |

## 3. Recovery with the face check (needs guardians)

| # | Do | Expected |
|---|---|---|
| 3.1 | Set two guardians (two more test accounts) in Recovery and security; start a recovery as the holder | Recovery request with guardian approvals pending |
| 3.2 | Approve as both guardians (`/guardian/requests`) | Request approved, time lock running |
| 3.3 | As the holder, on the request: **Confirm with your face** | "Face check passed. The extra wait was removed." Guardians' approvals still shown as required |
| 3.4 | Repeat 3.1–3.3 and let another person try at 3.3 (with their consent), or hold up a printed photo of yourself | "The face did not match the enrolled face. You can try again, or let the recovery continue with the longer wait." or a liveness failure. **The recovery must still be possible with the longer wait.** |
| 3.5 | Stop the biometric service (`docker stop audit-20261121-biometric-service-1`) during a recovery | "The face check service could not be reached…" or "temporarily unavailable"; recovery continues with the longer wait; nothing is locked. Start it again afterwards. |

## 4. Withdrawal and deletion

| # | Do | Expected |
|---|---|---|
| 4.1 | **Delete and withdraw consent** → confirm "Delete your face template?" | Toast "Your face template was deleted."; card back to **Set up face check** |
| 4.2 | Start a recovery and look for the face step | "Face check not possible — No face is enrolled for your account." Recovery still works with guardians |
| 4.3 | Ask Claude to run the deletion check on the isolated DB (counts only, no data shown) | 0 templates for your test user id |

## 5. Pass criteria

All of 1.x pass; every 2.x shows its message and changes nothing; 3.3 passes and 3.4/3.5 never block recovery;
4.x deletes. Record failures exactly as seen (screenshot + time) — they are bugs to fix, not to explain away.

## 6. What this test does not prove

It is not a presentation attack evaluation (`PAD_LAB_HANDOVER_PACKAGE.md`) and not a demographic accuracy study.
Holding up a photo in 3.4 is a smoke test only.
