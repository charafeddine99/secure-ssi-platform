"""SEC-02 / COND-A live probe: two identity-service instances over one MongoDB (isolated stack only).

Runs in a throwaway container on the isolated network (image audit-20261121-identity-service, so the
JWT proof builder is the platform's own) and calls instance A and B directly by address. The host
script (run_sec02_multi.sh) seeds a synthetic holder, expires a nonce, restarts an instance or
pauses MongoDB between phases. State between phases is kept in /state (scratch). Prints status
codes and counts only, never tokens, nonces, codes or passwords.

Usage: python sec02_multi_instance_probe.py <phase>   phases: core, after-expire, after-restart,
outage, memory
Env: A, B (instance base URLs), ISSUER_USER, ISSUER_PASS, HOLDER_USER, HOLDER_PASS, N (memory phase).
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import os
import sys
import threading
import time

import httpx
import pyotp
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.application.services.oid4vci_service import build_holder_jwt_proof
from app.infrastructure.crypto.multibase import encode_base58_btc
from app.infrastructure.persistence.oid4vci_transient_store import digest

A, B = os.environ["A"], os.environ["B"]
STATE = "/state/sec02_state.json"
GRANT = "urn:ietf:params:oauth:grant-type:pre-authorized_code"
http = httpx.Client(timeout=40)


def save(**values) -> None:
    current = json.load(open(STATE)) if os.path.exists(STATE) else {}
    current.update(values)
    json.dump(current, open(STATE, "w"))


def load() -> dict:
    return json.load(open(STATE))


def login(base: str, user: str, password: str) -> dict[str, str]:
    r = http.post(f"{base}/api/v1/auth/token", json={"username": user, "password": password})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['accessToken']}"}


def offer(issuer: dict[str, str]) -> str:
    r = http.post(f"{A}/api/v1/oid4vci/offers", headers=issuer, json={
        "credentialConfigurationIds": ["UniversityAffiliationCredential"],
        "subjectData": {"degree": "Master of Science", "affiliation": "student",
                        "programCode": "SYN-SEC-0202", "graduationYear": 2026},
        "ttlSeconds": 1800,
    })
    r.raise_for_status()
    return r.json()["preAuthorizedCode"]


def token(base: str, code: str) -> httpx.Response:
    return http.post(f"{base}/api/v1/oid4vci/token", data={"grant_type": GRANT, "pre-authorized_code": code})


def proof(nonce: str) -> str:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    did = "did:key:" + encode_base58_btc(bytes([0xED, 0x01]) + raw)
    issuer = http.get(f"{A}/api/v1/oid4vci/.well-known/openid-credential-issuer").json()["credential_issuer"]
    return build_holder_jwt_proof(holder_did=did, private_key=key, audience=issuer, nonce=nonce)


def credential(base: str, access: str, jwt: str) -> httpx.Response:
    return http.post(f"{base}/api/v1/oid4vci/credential", headers={"Authorization": f"Bearer {access}"},
                     json={"credential_configuration_id": "UniversityAffiliationCredential",
                           "proof": {"proof_type": "jwt", "jwt": jwt}})


def outcome(r: httpx.Response) -> str:
    try:
        body = r.json()
        code = body.get("error") if isinstance(body.get("error"), str) else (body.get("error") or {}).get("code")
    except ValueError:
        code = None
    return f"{r.status_code}{':' + code if code else ''}"


def tally(items: list[str]) -> dict[str, int]:
    return {k: items.count(k) for k in sorted(set(items))}


def parallel(n: int, call) -> list[str]:
    barrier = threading.Barrier(n, timeout=10)

    def run(i: int) -> str:
        barrier.wait()
        return outcome(call(i))

    with cf.ThreadPoolExecutor(n) as pool:
        return list(pool.map(run, range(n)))


def core() -> dict:
    issuer = login(A, os.environ["ISSUER_USER"], os.environ["ISSUER_PASS"])
    out: dict = {}
    # 1. token and nonce created on A, used on B
    t = token(A, offer(issuer))
    access, nonce = t.json()["access_token"], t.json()["c_nonce"]
    out["1_token_from_A_used_on_B"] = outcome(credential(B, access, proof(nonce)))
    # 2. one pre-authorized code sent 20 times at once, half to A and half to B
    code = offer(issuer)
    out["2_code_race_20_on_A_and_B"] = tally(parallel(20, lambda i: token(A if i % 2 else B, code)))
    # 3. one token + one proof sent 20 times at once to A and B
    t = token(A, offer(issuer))
    access, jwt = t.json()["access_token"], proof(t.json()["c_nonce"])
    out["3_credential_race_20_on_A_and_B"] = tally(parallel(20, lambda i: credential(A if i % 2 else B, access, jwt)))
    # 4. a step-up token issued on A, spent at once on A and B
    holder_user, holder_pass = os.environ["HOLDER_USER"], os.environ["HOLDER_PASS"]
    holder = login(A, holder_user, holder_pass)
    begin = http.post(f"{A}/api/v1/auth/mfa/totp", headers=holder, json={"password": holder_pass})
    totp = pyotp.TOTP(begin.json()["secret"])
    http.post(f"{B}/api/v1/auth/mfa/totp/confirm", headers=holder, json={"code": totp.now()}).raise_for_status()
    time.sleep(31)  # a TOTP code is single use; take the next step's code
    step = http.post(f"{A}/api/v1/auth/step-up", headers=holder,
                     json={"action": "recovery.decide", "resource": "sec02-probe", "code": totp.now()})
    step.raise_for_status()
    spend = {**holder, "X-Step-Up-Token": step.json()["stepUpToken"]}
    out["4_step_up_token_race_10_on_A_and_B"] = tally(parallel(10, lambda i: http.post(
        f"{(A if i % 2 else B)}/api/v1/auth/step-up/verify", headers=spend,
        json={"action": "recovery.decide", "resource": "sec02-probe"})))
    # prepare 5 (expiry) and 6 (restart): tokens from A, used in later phases
    t = token(A, offer(issuer))
    save(expire_token=t.json()["access_token"], expire_nonce_sha256=digest(t.json()["c_nonce"]),
         expire_jwt=proof(t.json()["c_nonce"]))
    t = token(A, offer(issuer))
    save(restart_token=t.json()["access_token"], restart_jwt=proof(t.json()["c_nonce"]))
    save(outage_code=offer(issuer))
    return out


def after_expire() -> dict:
    s = load()
    return {"5_expired_nonce_on_A": outcome(credential(A, s["expire_token"], s["expire_jwt"])),
            "5_expired_nonce_on_B": outcome(credential(B, s["expire_token"], s["expire_jwt"]))}


def after_restart() -> dict:
    s = load()
    return {"6_token_from_A_after_A_restart_used_on_B": outcome(credential(B, s["restart_token"], s["restart_jwt"]))}


def outage() -> dict:
    s = load()
    started = time.monotonic()
    out = {
        "7_nonce_while_store_down": outcome(http.post(f"{A}/api/v1/oid4vci/nonce")),
        "7_token_while_store_down": outcome(token(A, s["outage_code"])),
        "7_credential_while_store_down": outcome(credential(B, s["restart_token"], s["restart_jwt"])),
    }
    out["7_seconds"] = round(time.monotonic() - started, 1)
    return out


def memory() -> dict:
    n = int(os.environ.get("N", "20000"))
    started = time.monotonic()
    with httpx.Client(timeout=40, limits=httpx.Limits(max_connections=32)) as client, cf.ThreadPoolExecutor(32) as pool:
        codes = list(pool.map(lambda _: client.post(f"{A}/api/v1/oid4vci/nonce").status_code, range(n)))
    seconds = time.monotonic() - started
    return {"nonce_requests": n, "ok": codes.count(200), "seconds": round(seconds, 1),
            "per_request_ms": round(1000 * seconds * 32 / n, 2)}


if __name__ == "__main__":
    phase = sys.argv[1]
    result = {"core": core, "after-expire": after_expire, "after-restart": after_restart,
              "outage": outage, "memory": memory}[phase]()
    print(json.dumps({phase: result}))
