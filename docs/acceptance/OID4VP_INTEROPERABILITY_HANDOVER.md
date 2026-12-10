# OpenID4VP interoperability and conformance: handover

Status: **no OpenID Foundation conformance run and no interoperability event yet.** The tests below are the
team's own and are reported separately from any independent result. A conformance run needs a public HTTPS
endpoint (BLOCKED_EXTERNAL until the owner provides one).

## 1. Profile implemented

| Feature | Supported | Notes |
|---|---|---|
| Specification baseline | OpenID4VP 1.0 (request by reference, DCQL, direct_post) | Verifier and same-platform wallet |
| Request delivery | `request_uri` with a signed request object (JAR, `typ: oauth-authz-req+jwt`, EdDSA/Ed25519) | By-value `request` refused for safety |
| `request_uri_method` | `get` (default) and `post` with `wallet_metadata` + `wallet_nonce` (5.10); wallet enforces the nonce echo | `c13c01f` |
| Client identifier | `decentralized_identifier:` prefix with a public `did:jwk` | Key taken only from the client_id in the link |
| Query language | DCQL; legacy Presentation Exchange converted to DCQL internally | Unsupported DCQL features are refused with a reason code |
| Response mode | `direct_post` | `direct_post.jwt` (encrypted responses) not supported |
| Credential format | W3C VC Data Model 2.0, `ldp_vc` with Data Integrity `eddsa-jcs-2022` (`eddsa-rdfc-2022` recognised) | SD-JWT VC and ISO mdoc not supported |
| Presentation | `ldp_vp` with Data Integrity proof binding nonce and domain (client_id) | |
| Status | Bitstring Status List | Revocation checked at verification |
| Replay and freshness | Single-use nonce and state, session expiry, request object `exp` ≤ 10 min | |
| Wallet answering external verifiers | **No.** A valid request from a verifier outside this platform is refused with `EXTERNAL_VERIFIER_UNSUPPORTED` | Main gap for interoperability |
| x509 / verifier attestation / transaction data | Not supported | |

## 2. Internal test evidence (not conformance)

| Test | Result | Where |
|---|---|---|
| Unit and integration (request object, resolver, fetcher, POST method, sessions, DCQL) | Part of identity suite: 1702 passed, 12 skipped (latest full run) | `services/identity-service/tests` |
| Live negative suite on the isolated stack (replay, other nonce, edited nonce, other client_id, state mismatch, expired request, refused consent, other holder, non-matching DCQL, fraud outage, revoked credential; valid accepted) | 16/16 | `evidence/wp33_oid4vp_negative_results.json` |
| SSRF on `request_uri` | 13/13 refused before connecting | `evidence/wp33_ssrf_live_results.json` |
| `request_uri_method=post` through the gateway | 6/6 | `evidence/wp33_request_uri_post_live.json` |
| Expired credential: wallet refuses; verifier REJECTED with `expirationValid: false`, `signatureValid: true` | Pass | `evidence/wp33_expired_verifier_live.json` |

(`evidence/` paths refer to the WP-33 delivery folder; the scripts are in
`audit/existing-system-verification/evidence/scripts/`.)

## 3. What a conformance or interop session needs

1. A public HTTPS deployment of the verifier (staging), `IDENTITY_PUBLIC_ORIGIN` set to it, and
   `OID4VP_REQUEST_SIGNING_KEY` set to a stable key.
2. Register the verifier in the OpenID Foundation conformance suite as an OpenID4VP **verifier** test plan with:
   request_uri signed, client_id prefix `decentralized_identifier`, response mode `direct_post`, credential format
   `ldp_vc`. Expect failures for formats the suite requires that we do not support (SD-JWT VC, mdoc); record them
   as "not implemented", not as passes.
3. Wallet-side interoperability needs a product decision first: the wallet currently refuses external verifiers by
   design (it cannot yet post to an external `response_uri`).
4. Store the suite's exported logs and the commit hash with the result.

## 4. Result record

| Date | Suite / event | Plan | Commit | Result | Log file |
|---|---|---|---|---|---|
| | | | | | |
