"""End to end: metadata, offer links and proof checks all use the configured issuer identifier.

Offer links used to take the issuer from the request's Host header; now a forged Host header
changes nothing. Synthetic accounts and keys only.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.main import app

pytestmark = pytest.mark.usefixtures("legacy_accounts_migrated_to_organizations")

ISSUER = "https://issuer.sec-test.example"
client = TestClient(app)


@pytest.fixture(autouse=True)
def configured_issuer(monkeypatch):
    monkeypatch.setenv("IDENTITY_OID4VCI_CREDENTIAL_ISSUER", ISSUER)


def _issuer_headers() -> dict[str, str]:
    res = client.post("/api/v1/auth/token", json={"username": "issuer@example.test", "password": "Issuer-Prototype-2026!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


def test_metadata_advertises_the_configured_identifier() -> None:
    meta = client.get("/api/v1/oid4vci/.well-known/openid-credential-issuer").json()
    assert meta["credential_issuer"] == ISSUER
    assert meta["token_endpoint"] == ISSUER + "/api/v1/oid4vci/token"


def test_offer_link_names_the_configured_issuer_even_with_a_forged_host_header() -> None:
    res = client.post(
        "/api/v1/oid4vci/offers",
        json={
            "credentialConfigurationIds": ["UniversityAffiliationCredential"],
            "subjectData": {"degree": "Master of Science", "affiliation": "student",
                            "programCode": "SYN-ISS-0101", "graduationYear": 2026},
            "ttlSeconds": 600,
        },
        headers={**_issuer_headers(), "Host": "attacker.example"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    offer = json.loads(parse_qs(urlsplit(body["deepLinkUri"]).query)["credential_offer"][0])
    assert offer["credential_issuer"] == ISSUER
    assert "attacker.example" not in body["deepLinkUri"]
