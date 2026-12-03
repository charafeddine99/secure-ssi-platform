"""Password-spraying guard: unit behaviour, its place in the sign-in proxy, and synthetic
false-positive / false-negative checks (shared NAT, slow spray, distributed spray)."""

import json
import random

import pytest
from fastapi.testclient import TestClient

from app.api.routes import proxy as proxy_routes
from app.core import spray_guard as guard_module
from app.core.spray_guard import LoginSprayGuard, SprayGuardSettings, load_spray_guard_settings
from app.main import app


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def guard(clock: Clock, **overrides) -> LoginSprayGuard:
    settings = SprayGuardSettings(enabled=True, **{"distinct_accounts": 20, "window_seconds": 600,
                                                   "cooldown_seconds": 300, "max_cooldown_seconds": 900,
                                                   **overrides})
    return LoginSprayGuard(settings, clock=clock, key=b"k" * 32)


def ref(g: LoginSprayGuard, name: str) -> str:
    return g.account_ref(json.dumps({"username": name, "password": "x"}).encode())


def attempt(g: LoginSprayGuard, source: str, name: str, ok: bool) -> bool:
    """One sign-in attempt; returns False when the guard paused it before it reached identity."""
    account = ref(g, name)
    if g.retry_after(source, account) is not None:
        return False
    g.record(source, account, 200 if ok else 401)
    return True


def test_settings_default_off_and_bounds() -> None:
    assert load_spray_guard_settings({}) == SprayGuardSettings()
    assert load_spray_guard_settings({"GATEWAY_LOGIN_SPRAY_GUARD_ENABLED": "true"}).enabled is True
    with pytest.raises(RuntimeError):
        load_spray_guard_settings({"GATEWAY_LOGIN_SPRAY_DISTINCT_ACCOUNTS": "2"})
    with pytest.raises(RuntimeError):
        load_spray_guard_settings({"GATEWAY_LOGIN_SPRAY_GUARD_ENABLED": "yes"})


def test_disabled_guard_never_pauses() -> None:
    g = LoginSprayGuard(SprayGuardSettings(enabled=False))
    for i in range(100):
        g.record("203.0.113.9", "a" * 32 if i else None, 401)
    assert g.retry_after("203.0.113.9", "a" * 32) is None


def test_spray_from_one_address_is_paused_and_not_permanent() -> None:
    clock = Clock()
    g = guard(clock)
    for i in range(19):
        assert attempt(g, "198.51.100.7", f"user{i}@example.test", ok=False)
    assert attempt(g, "198.51.100.7", "user19@example.test", ok=False)  # the 20th different account fails
    assert g.retry_after("198.51.100.7", ref(g, "user20@example.test")) == 300
    assert g.retry_after("192.0.2.1", ref(g, "user20@example.test")) is None  # other addresses unaffected
    clock.now += 301
    assert g.retry_after("198.51.100.7", ref(g, "user20@example.test")) is None
    for i in range(20, 40):  # it carries on: the next pause is longer, up to the cap
        attempt(g, "198.51.100.7", f"user{i}@example.test", ok=False)
    assert g.retry_after("198.51.100.7", ref(g, "x@example.test")) == 600
    clock.now += 601
    for i in range(40, 60):
        attempt(g, "198.51.100.7", f"user{i}@example.test", ok=False)
    assert g.retry_after("198.51.100.7", ref(g, "x@example.test")) == 900  # capped


def test_corrected_typos_do_not_count() -> None:
    g = guard(Clock())
    for i in range(200):
        assert attempt(g, "10.0.0.1", f"user{i}@example.test", ok=False)
        assert attempt(g, "10.0.0.1", f"user{i}@example.test", ok=True)
    assert g.retry_after("10.0.0.1", ref(g, "new@example.test")) is None


def test_known_accounts_still_sign_in_during_a_pause() -> None:
    g = guard(Clock())
    assert attempt(g, "10.0.0.1", "colleague@example.test", ok=True)
    for i in range(20):
        attempt(g, "10.0.0.1", f"victim{i}@example.test", ok=False)
    assert g.retry_after("10.0.0.1", ref(g, "stranger@example.test")) == 300
    assert g.retry_after("10.0.0.1", ref(g, "colleague@example.test")) is None


def test_usernames_are_only_kept_as_keyed_hashes() -> None:
    g = guard(Clock())
    attempt(g, "10.0.0.1", "secret-name@example.test", ok=False)
    state = repr(g._sources)
    assert "secret-name" not in state
    assert ref(g, "Secret-Name@example.test ") == ref(g, "secret-name@example.test")
    assert g.account_ref(b"not json") is None and g.account_ref(b'{"username": ""}') is None


# --- Synthetic false-positive / false-negative scenarios --------------------------------------------


def shared_nat_day(users: int, typo_rate: float, give_up_rate: float, seed: int = 7) -> dict:
    """Legitimate people behind one address over ten minutes: some mistype first, a few give up."""
    rng = random.Random(seed)
    clock = Clock()
    g = guard(clock)
    refused = 0
    for i in range(users):
        clock.now += 600 / users
        name = f"student{i}@example.test"
        if rng.random() < typo_rate:
            refused += not attempt(g, "nat", name, ok=False)
            if rng.random() < give_up_rate / max(typo_rate, 1e-9):
                continue
        refused += not attempt(g, "nat", name, ok=True)
    return {"refused": refused, "paused": g.retry_after("nat", ref(g, "anyone@example.test")) is not None}


@pytest.mark.parametrize("users", [100, 500, 2000])
def test_busy_shared_address_is_not_paused(users: int) -> None:
    result = shared_nat_day(users, typo_rate=0.05, give_up_rate=0.002)
    assert result == {"refused": 0, "paused": False}


def test_slow_spray_below_the_window_is_a_known_miss() -> None:
    clock = Clock()
    g = guard(clock)
    for i in range(100):  # one account every minute: 10 per window, never 20
        clock.now += 60
        assert attempt(g, "198.51.100.7", f"user{i}@example.test", ok=False)


def test_distributed_spray_is_a_known_miss() -> None:
    g = guard(Clock())
    for source in range(50):  # 50 addresses, 4 accounts each
        for i in range(4):
            assert attempt(g, f"botnet-{source}", f"user{source * 4 + i}@example.test", ok=False)


# --- In the sign-in proxy ------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.content = json.dumps({"error": {"code": "INVALID_CREDENTIALS"}} if status_code == 401 else {}).encode()
        self.headers = {"content-type": "application/json"}


def test_proxy_pauses_sign_in_before_it_reaches_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    forwarded = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def request(self, *, method, url, **_kwargs):
            forwarded.append(url)
            return FakeResponse(401)

    monkeypatch.setattr(proxy_routes.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    monkeypatch.setattr(proxy_routes, "SPRAY_GUARD", guard(Clock(), distinct_accounts=5))
    client = TestClient(app)
    for i in range(5):
        response = client.post("/api/v1/identity/auth/token", json={"username": f"u{i}@example.test", "password": "x"})
        assert response.status_code == 401
    paused = client.post("/api/v1/identity/auth/token", json={"username": "u9@example.test", "password": "x"})
    assert paused.status_code == 429
    assert paused.headers["retry-after"] == "300"
    assert paused.json()["error"]["code"] == "SIGN_IN_PAUSED"
    assert len(forwarded) == 5  # the paused attempt never reached the identity service
    other = client.get("/api/v1/identity/health")  # nothing else is paused
    assert other.status_code != 429


def test_module_guard_is_off_by_default() -> None:
    assert guard_module.SPRAY_GUARD.enabled is False
