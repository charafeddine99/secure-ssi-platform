# QR and presentation: physical test guide (owner)

Who: the owner, with a real laptop and a real phone. Where: the isolated test stack `audit-20261121` behind an
HTTPS tunnel (`OWNER_PHYSICAL_TEST_CHECKLIST.md` §2). Synthetic test accounts only. The engineering team ran these
flows in a desktop browser with automation; **no phone camera test has been done.**

Design reminder (owner decision A + C): the verifier QR is for a screen the verifier controls; the holder's
consent page shows the trust-registry status and warns about relayed requests. Physical proximity (option D) is
out of scope.

Evidence folder: `Downloads\secure-ssi-physical-tests\qr\`, files `Q-<step>-<device>.png`.

## 0. Preparation

| Step | Do | Expected |
|---|---|---|
| 0.1 | Stack up, tunnel up, origin set (`wp33_phone_origin.sh <scratch> https://<tunnel host>`) | Script prints the origin; identity and gateway healthy |
| 0.2 | Laptop: sign in as the **verifier** test account (trust-approved organization) at `https://<tunnel host>` | Verifier workspace |
| 0.3 | Phone: sign in as the **holder** test account at the same address | Wallet with at least one active credential (issue one first via the issuer test account if needed) |

## 1. Issuance by QR (credential offer)

| # | Do | Expected |
|---|---|---|
| 1.1 | Laptop, issuer account: create a credential offer for the holder; a QR and a transaction code appear | QR shown |
| 1.2 | Phone: scan the QR with the phone's own camera app and open the link in the browser where the holder is signed in. (The wallet has no built-in scanner; Wallet → **Receive or share** `/wallet/scan` accepts the pasted link instead.) | "Review credential offer" with issuer name and credential type |
| 1.3 | Enter the transaction code; accept | Progress steps ("Exchanging the pre-authorized code…", "Signing the holder proof…", "Requesting the signed credential") then the credential in the wallet |
| 1.4 | Scan the same QR again | Refused (offer already used); no second credential |
| 1.5 | Enter a wrong transaction code on a new offer | Refused; nothing issued |

## 2. Presentation, cross-device (the main relay case)

| # | Do | Expected |
|---|---|---|
| 2.1 | Laptop, verifier: **New presentation request** (`/verifier/request`), choose fields and a purpose of ≥ 10 characters, create; click **Show a QR code for a screen you control** | QR under the warning "Only on your own screen". If you see "Not for a phone camera", the public HTTPS origin is not set: redo step 0.1 |
| 2.2 | Phone: scan the QR with the camera app, open the link | Consent page "Review a verification request": verifier name, trust-registry status, purpose, requested fields, and the warning "Request from another screen" |
| 2.3 | Try to send without ticking "I have read the warnings above…" | Send disabled |
| 2.4 | Tick both boxes, send | Phone: "The verifier accepted the presentation". Laptop: status turns to verified with the disclosed attributes |
| 2.5 | Scan the same QR again | "This request cannot be answered" (already used) |
| 2.6 | Create a request with a 1-minute lifetime, wait 2 minutes, scan | Expired; laptop shows "The request expired before a presentation arrived." |
| 2.7 | Create a request and press **Decline** on the phone | Phone "You declined this request"; laptop "The holder declined…" |

## 3. Relay / phishing scenarios (must warn, never silently accept)

| # | Do | Expected |
|---|---|---|
| 3.1 | Take a photo of the verifier QR and send it to the phone by message; open it from the message | Consent page still shows "Request from another screen" — continue only if you scanned it yourself. Take a screenshot; do **not** treat a missing warning as a pass |
| 3.2 | Create a request as a verifier account whose organization is **not** trust-approved (or suspended) | Strong warning "This verifier is not in the trust registry" or "This verifier is suspended or not approved" |
| 3.3 | Open the verifier link from a different site (paste it into a page on another host and click) | "The site you came from is not this verifier" naming both hosts |
| 3.4 | Open the link by typing it into the address bar | "Where this link came from is unknown" |
| 3.5 | Stop the trust registry lookup (ask Claude to stop only the isolated identity's registry, or turn off Wi-Fi at the right moment) | "The verifier could not be checked" — no green trust badge |

## 4. Camera and device problems on the phone

| # | Do | Expected |
|---|---|---|
| 4.1 | Paste a verifier link into `/wallet/scan` instead of scanning | Same consent page as 2.2 |
| 4.2 | Paste a random link (a web shop address) into `/wallet/scan` | "The link could not be read." |
| 4.3 | Rotate the phone, dark mode, large font size | Consent page readable, buttons reachable |

## 5. Pass criteria

1.x and 2.x complete with the stated results; every 3.x shows its warning; no presentation is ever sent without
both ticks. Record exact text and time of anything different.

## 6. Not covered here

Proximity binding (BLE/NFC), external wallets, and external verifiers (the wallet refuses them by design; see
`OID4VP_INTEROPERABILITY_HANDOVER.md`).
