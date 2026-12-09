"""ISOLATED stack only: issue a correctly signed credential whose validity ended yesterday.

Runs the platform's own OID4VCI flow in-process against the isolated database; only the issuance step sees
a clock 366 days in the past, so validFrom/validUntil are in the past and everything else is real.
"""
import json, os, sys
from datetime import datetime, timedelta, timezone
# Run inside the isolated identity container only: docker exec -i -e WP33_PW=... -w /app audit-20261121-identity-service-1 python - < this file
from fastapi.testclient import TestClient
from app.application.services import oid4vci_service as module
from app.main import app

real = module.datetime
class Past(real):
    @classmethod
    def now(cls, tz=None):
        return real.now(tz) - timedelta(days=366)
original = module.Oid4vciService._build_and_persist_credential
def shifted(self, *a, **k):
    module.datetime = Past
    try:
        return original(self, *a, **k)
    finally:
        module.datetime = real
module.Oid4vciService._build_and_persist_credential = shifted

pw = json.loads(os.environ["WP33_PW"])
with TestClient(app) as c:
    def tok(u, p):
        r = c.post("/api/v1/auth/token", json={"username": u, "password": p}); assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['accessToken']}"}
    iss, hol = tok("issuer@example.test", pw["ISSUER"]), tok("holder@example.test", pw["HOLDER"])
    wallet = c.get("/api/v1/wallets", headers=hol).json()["items"][0]["walletId"]
    offer = c.post("/api/v1/oid4vci/offers", headers=iss, json={"credentialConfigurationIds": ["UniversityAffiliationCredential"],
        "subjectData": {"affiliation": "student", "programCode": "SYN-WP33-EXPIRED", "degree": "Master of Science", "graduationYear": 2028}, "ttlSeconds": 600}).json()
    from urllib.parse import unquote
    code = json.loads(unquote((offer.get("deepLinkUri") or offer["qrPayload"]).split("credential_offer=")[1]))["grants"]["urn:ietf:params:oauth:grant-type:pre-authorized_code"]["pre-authorized_code"]
    t = c.post("/api/v1/oid4vci/token", data={"grant_type": "urn:ietf:params:oauth:grant-type:pre-authorized_code", "pre-authorized_code": code}).json()
    meta = c.get("/api/v1/oid4vci/.well-known/openid-credential-issuer").json()
    proof = c.post("/api/v1/oid4vci/holder-proof", headers=hol, json={"walletId": wallet, "audience": meta["credential_issuer"], "nonce": t["c_nonce"]}).json()
    r = c.post("/api/v1/oid4vci/credential", headers={"Authorization": f"Bearer {t['access_token']}"},
               json={"credentialConfigurationId": "UniversityAffiliationCredential", "proof": {"proofType": "jwt", "jwt": proof["jwt"]}, "walletId": wallet})
    vc = r.json().get("credential", {})
    print(json.dumps({"status": r.status_code, "id": vc.get("id"), "validFrom": vc.get("validFrom"), "validUntil": vc.get("validUntil"), "signed": "proof" in vc}))
