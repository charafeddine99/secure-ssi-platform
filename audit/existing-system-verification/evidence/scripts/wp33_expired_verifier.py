"""ISOLATED stack only (docker exec -i -e WP33_PW=... -w /app audit-20261121-identity-service-1 python - < this file).

A wallet that skips its own expiry gate sends an expired credential; the verifier must refuse.

The in-process wallet check is told 'now' is 366 days earlier, so it builds the VP. The verifier side runs
unchanged on the real clock.
"""
import json, os
from datetime import timedelta
from fastapi.testclient import TestClient
from app.application.services import presentation_service as ps
from app.main import app

orig = ps._PresentationCredentialInspector.require_for_creation
def lenient(self, ids, *, now, **kw):
    return orig(self, ids, now=now - timedelta(days=366), **kw)
ps._PresentationCredentialInspector.require_for_creation = lenient

pw = json.loads(os.environ["WP33_PW"])
with TestClient(app) as c:
    def tok(u, p):
        r = c.post("/api/v1/auth/token", json={"username": u, "password": p}); assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['accessToken']}"}
    ver, hol = tok("verifier@example.test", pw["VERIFIER"]), tok("holder@example.test", pw["HOLDER"])
    w = c.get("/api/v1/wallets", headers=hol).json()["items"][0]
    creds = c.get(f"/api/v1/wallets/{w['walletId']}/credentials", headers=hol).json()["credentials"]
    raw = [x.get("credential") or x.get("raw") or x.get("rawCredential") or x for x in creds]
    vc = next(x for x in raw if x.get("credentialSubject", {}).get("programCode") == "SYN-WP33-EXPIRED")
    sid = c.post("/api/v1/oid4vp/requests", headers=ver, json={"purpose": "Expired credential check S-06",
        "requestedCredentialTypes": ["UniversityAffiliationCredential"], "requestedFields": ["affiliation"], "ttlSeconds": 600}).json()["sessionId"]
    claims = {k: v for k, v in vc["credentialSubject"].items() if k != "id"}
    consent = c.post(f"/api/v1/oid4vp/requests/{sid}/wallet-consent", headers=hol, json={"walletId": w["walletId"], "holderDid": w["holderDid"],
        "action": "APPROVE", "approvedCredentials": [vc["id"]], "approvedClaims": claims, "rejectedClaims": []})
    vp = c.post("/api/v1/oid4vp/wallet-presentation", headers=hol, json={"sessionId": sid, "walletId": w["walletId"], "credentialIds": [vc["id"]], "disclosedClaims": claims})
    out = {"validUntil": vc.get("validUntil"), "consent": consent.status_code, "vpBuilt": vp.status_code}
    if vp.status_code == 200:
        resp = c.post("/api/v1/oid4vp/response", json={"sessionId": sid, "vpToken": vp.json()["vpToken"], "disclosedClaims": claims})
        result = (resp.json() or {}).get("result") or {}
        out.update({"responseStatus": resp.status_code, "finalPolicyResult": result.get("finalPolicyResult"), "expirationValid": result.get("expirationValid"),
                    "signatureValid": result.get("signatureValid"), "issuerTrusted": result.get("issuerTrusted")})
        status = c.get(f"/api/v1/oid4vp/requests/{sid}", headers=ver).json()
        out["verifierSessionStatus"] = status.get("status")
    out["pass"] = out.get("finalPolicyResult") not in ("ACCEPTED",) and out.get("expirationValid") is False
    print(json.dumps(out))
