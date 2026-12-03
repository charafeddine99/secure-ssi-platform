"""COND-A live probe: two api-gateway replicas in front of the ISOLATED audit stack.

Runs inside a long-lived container on the isolated network whose name is the gateway's trusted proxy
(GATEWAY_TRUSTED_PROXY_HOST), so it may set X-Real-IP to stand for different client addresses (the
documentation range 198.18.0.0/15). Phase c9 runs from another, untrusted container instead and
checks that a forged X-Real-IP is ignored there. The host script (run_cond_a_multi.sh) restarts a
replica or pauses Redis between phases. Prints status codes and error codes only, never passwords
or tokens.

Usage: python cond_a_multi_gateway_probe.py <phase>
phases: c1 c2 c3-fill c3-check c4 c6 c7 c8 c9 latency outage recovered
Env: G1, G2 (replica base URLs), U1_USER, U1_PASS, U2_USER, U2_PASS, RUN (makes addresses unique per run).
"""

from __future__ import annotations

import collections
import concurrent.futures as cf
import json
import os
import statistics
import sys
import time

import httpx

G1, G2 = os.environ["G1"], os.environ["G2"]
RUN = int(os.environ.get("RUN", "1")) % 200
STATE = "/state/cond_a_state.json"
http = httpx.Client(timeout=30)


def ip(n: int) -> str:
    return f"198.18.{RUN}.{n}"


def save(**values) -> None:
    current = json.load(open(STATE)) if os.path.exists(STATE) else {}
    current.update(values)
    json.dump(current, open(STATE, "w"))


def load() -> dict:
    return json.load(open(STATE)) if os.path.exists(STATE) else {}


def label(response: httpx.Response) -> str:
    try:
        code = response.json().get("error", {}).get("code")
    except Exception:  # noqa: BLE001 - only the status matters then
        code = None
    return f"{response.status_code}:{code}" if code else str(response.status_code)


def nonce(base: str, client: str | None) -> httpx.Response:
    return http.post(f"{base}/api/v1/oid4vci/nonce", headers={"X-Real-IP": client} if client else {})


def sign_in(base: str, client: str, user: str, password: str) -> httpx.Response:
    return http.post(f"{base}/api/v1/identity/auth/token", headers={"X-Real-IP": client},
                     json={"username": user, "password": password})


def tally(labels) -> dict[str, int]:
    return dict(sorted(collections.Counter(labels).items()))


def alternate(n: int, client: str) -> list[str]:
    return [label(nonce(G1 if i % 2 == 0 else G2, client)) for i in range(n)]


def phase(name: str) -> dict:
    if name == "trust":  # precondition: both replicas count X-Real-IP from this container, not its own address
        out = {}
        for tag, base in (("G1", G1), ("G2", G2)):
            remaining = [http.get(f"{base}/api/v1/oid4vci/.well-known/openid-credential-issuer",
                                  headers={"X-Real-IP": ip(200 + n + (0 if tag == "G1" else 10))}).headers.get("X-RateLimit-Remaining")
                         for n in range(3)]
            out[tag] = remaining
        honoured = all(len(set(v)) == 1 for v in out.values())  # a fresh budget for every address
        if not honoured:
            raise SystemExit(json.dumps({"trust": {"x_real_ip_honoured": False, **out}}))
        return {"x_real_ip_honoured": True, **out}
    if name == "c1":  # 40 nonce requests from one address, alternating replicas (strict tier: 30/min)
        save(c1_started=time.time())
        codes = alternate(40, ip(1))
        return {"1_shared_limit_40_alternating": tally(codes), "first_429_at": next(
            (i + 1 for i, c in enumerate(codes) if c.startswith("429")), None)}
    if name == "c2":  # 60 at once, split over both replicas
        with cf.ThreadPoolExecutor(60) as pool:
            codes = list(pool.map(lambda i: label(nonce(G1 if i % 2 else G2, ip(2))), range(60)))
        return {"2_parallel_60_on_two_replicas": tally(codes)}
    if name == "c3-fill":  # the whole budget on G1, then the host restarts G1
        return {"3_fill_30_on_G1": tally(label(nonce(G1, ip(3))) for _ in range(30))}
    if name == "c3-check":
        return {"3_after_G1_restart_on_G1": label(nonce(G1, ip(3))), "3_after_G1_restart_on_G2": label(nonce(G2, ip(3)))}
    if name == "c4":  # NAT and one account from several addresses (account throttle, MAX_FAILURES=3)
        u1, p1, u2, p2 = (os.environ[k] for k in ("U1_USER", "U1_PASS", "U2_USER", "U2_PASS"))
        nat = ip(4)
        wrong = [label(sign_in(G1 if i % 2 == 0 else G2, nat, u1, p1 + "-wrong")) for i in range(4)]
        return {
            "4_u1_wrong_password_4x_alternating": wrong,
            "4_nat_other_account_u2_same_address": label(sign_in(G2, nat, u2, p2)),
            "5_u1_right_password_from_other_address_G1": label(sign_in(G1, ip(5), u1, p1)),
            "5_u1_right_password_from_third_address_G2": label(sign_in(G2, ip(6), u1, p1)),
        }
    if name == "c6":  # spray: five different unknown accounts fail from one address, split over replicas
        u2, p2 = os.environ["U2_USER"], os.environ["U2_PASS"]
        src = ip(7)
        known = label(sign_in(G1, src, u2, p2))  # someone who signs in here regularly
        failures = [label(sign_in(G1 if n % 2 == 0 else G2, src, f"spray{n}.{RUN}@unknown.test", "Wrong-pass-1"))
                    for n in range(5)]
        new_g1 = sign_in(G1, src, f"new.{RUN}@unknown.test", "Wrong-pass-1")
        new_g2 = sign_in(G2, src, f"new2.{RUN}@unknown.test", "Wrong-pass-1")
        return {
            "6_known_good_first": known,
            "6_five_failures_alternating": failures,
            "6_new_account_on_G1_after": label(new_g1), "6_retry_after_G1": new_g1.headers.get("Retry-After"),
            "6_new_account_on_G2_after": label(new_g2),
            "6_known_good_account_still_allowed": label(sign_in(G2, src, u2, p2)),
            "6_other_address_not_paused": label(sign_in(G1, ip(8), f"other.{RUN}@unknown.test", "Wrong-pass-1")),
        }
    if name == "c7":  # second-factor endpoints share the strict per-address limit on both replicas
        src = ip(9)
        codes = []
        for i in range(40):
            base = G1 if i % 2 == 0 else G2
            path = "/api/v1/identity/auth/step-up" if i % 4 < 2 else "/api/v1/identity/auth/mfa/totp/confirm"
            codes.append(label(http.post(f"{base}{path}", headers={"X-Real-IP": src}, json={"code": "000000"})))
        return {"7_step_up_and_totp_40_alternating": tally(codes)}
    if name == "c8":  # the window of c1's address ends
        wait = max(0.0, load().get("c1_started", time.time()) + 62 - time.time())
        time.sleep(wait)
        return {"8_waited_seconds": round(wait, 1), "8_after_window_G1": label(nonce(G1, ip(1))),
                "8_after_window_G2": label(nonce(G2, ip(1)))}
    if name == "c9":  # untrusted caller: X-Real-IP must be ignored, its own address is counted
        codes = [label(http.post(f"{G1 if i % 2 == 0 else G2}/api/v1/oid4vci/nonce",
                                 headers={"X-Real-IP": f"203.0.113.{i % 250 + 1}"})) for i in range(35)]
        return {"9_forged_x_real_ip_35_from_untrusted_container": tally(codes)}
    if name == "latency":  # ordinary tier, sequential, one replica; per request milliseconds
        out = {}
        for tag, base, host in (("G1", G1, 10), ("G2", G2, 11)):
            times = []
            for _ in range(150):
                started = time.perf_counter()
                r = http.get(f"{base}/api/v1/oid4vci/.well-known/openid-credential-issuer", headers={"X-Real-IP": ip(host)})
                times.append((time.perf_counter() - started) * 1000)
                assert r.status_code == 200, r.status_code
            times.sort()
            out[tag] = {"n": len(times), "median_ms": round(statistics.median(times), 2),
                        "p95_ms": round(times[int(len(times) * 0.95) - 1], 2), "max_ms": round(times[-1], 2)}
        return {"latency_standard_tier": out}
    if name == "outage":  # Redis paused by the host
        u2, p2 = os.environ["U2_USER"], os.environ["U2_PASS"]
        standard = [label(http.get(f"{G1}/api/v1/oid4vci/.well-known/openid-credential-issuer",
                                   headers={"X-Real-IP": ip(12)})) for _ in range(5)]
        started = time.perf_counter()
        strict = [label(nonce(G1 if i % 2 == 0 else G2, ip(13))) for i in range(6)]
        elapsed = (time.perf_counter() - started) * 1000 / 6
        retry = nonce(G1, ip(13)).headers.get("Retry-After")
        return {"10_strict_nonce_during_outage": tally(strict), "10_strict_retry_after": retry,
                "10_strict_mean_ms": round(elapsed, 1),
                "10_sign_in_during_outage": label(sign_in(G2, ip(14), u2, p2)),
                "10_standard_during_outage": tally(standard)}
    if name == "recovered":  # a few seconds after Redis is back
        time.sleep(3)
        return {"10_nonce_after_recovery_G1": label(nonce(G1, ip(15))), "10_nonce_after_recovery_G2": label(nonce(G2, ip(15))),
                "10_sign_in_after_recovery": label(sign_in(G1, ip(15), os.environ["U2_USER"], os.environ["U2_PASS"]))}
    raise SystemExit(f"unknown phase {name}")


if __name__ == "__main__":
    print(json.dumps({sys.argv[1]: phase(sys.argv[1])}))
