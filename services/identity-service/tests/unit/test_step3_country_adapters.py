"""STEP 3: country adapters and verification signals (offline, in-memory, no network).

Registry answers are authoritative only about the entity; DNS and e-mail domain are supporting only. No
signal decides: every application waits for a trust reviewer, and with no provider (the default) the
registry signal is UNAVAILABLE.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.application.services import organization_service as module
from app.application.services.organization_service import ORGANIZATIONS, OrganizationService
from app.application.services.organization_verification_adapters import (
    GENERIC,
    SignalKind,
    SignalOutcome,
    SignalStrength,
    VerificationSignal,
    default_adapters,
    email_domain_signal,
)
from app.domain.auth import AuthenticatedPrincipal
from app.domain.organization import EVIDENCE_SOURCES, OrganizationStateError, OrganizationType
from app.domain.permissions import Role, permissions_for_roles
from app.infrastructure.persistence.memory_db import MemoryDatabase


def person(user_id: str, email: str, *roles: Role) -> AuthenticatedPrincipal:
    roles = roles or (Role.HOLDER,)
    return AuthenticatedPrincipal(id=user_id, username=email, display_name=email, roles=roles,
                                  permissions=permissions_for_roles(roles), authentication_source="test",
                                  session_id=f"s-{user_id}")


ALICE = person("a" * 24, "alice@uni.example")
OUTSIDER = person("b" * 24, "someone@freemail.example")
REVIEWER = person("d" * 24, "reviewer@platform.example", Role.ADMIN)
REVIEWER_2 = person("9" * 24, "second-reviewer@platform.example", Role.ADMIN)  # STEP 5: two approvals


class Registry:
    name = "test register"

    def __init__(self, outcome: SignalOutcome | None = None, *, fail: bool = False, kind: SignalKind = SignalKind.REGISTRY):
        self.outcome, self.fail, self.kind, self.asked = outcome, fail, kind, 0

    def lookup(self, organization: Any) -> VerificationSignal:
        self.asked += 1
        if self.fail:
            raise TimeoutError("register down")
        return VerificationSignal(self.kind, self.outcome or SignalOutcome.MATCH, self.name, "test answer")


class Probe:
    def __init__(self, outcome: SignalOutcome) -> None:
        self.outcome = outcome

    def check(self, organization: Any) -> VerificationSignal:
        return VerificationSignal(SignalKind.DNS, self.outcome, "dns txt", "challenge record")


def service(provider: Registry | None = None, probe: Probe | None = None) -> OrganizationService:
    module._indexes_ready = False
    providers = {"TR": {OrganizationType.UNIVERSITY: provider}} if provider else None
    return OrganizationService(MemoryDatabase(), clock=lambda: datetime.now(UTC), record=lambda *a: None,
                               adapters=default_adapters(providers), domain_probe=probe)


def apply(svc: OrganizationService, who: AuthenticatedPrincipal = ALICE, *, jurisdiction: str = "TR",
          domain: str | None = "uni.example") -> dict[str, Any]:
    return svc.apply(who, legal_name="Example University", organization_type="UNIVERSITY", jurisdiction=jurisdiction,
                     registration_reference="ref", official_domain=domain, website=None, official_contact="line",
                     applicant_title="Registrar", authority_evidence="letter", requested_capabilities=["ISSUER"],
                     intended_use="diplomas")


def automated(svc: OrganizationService, org: str) -> dict[str, Any]:
    return svc.verification_records(org)[0]


def signals(record: dict[str, Any]) -> dict[str, dict[str, str]]:
    return {s["kind"]: s for s in record["evidence"]["signals"]}


# ------------------------------------------------------------------ adapter lookup
@pytest.mark.parametrize("text", ["TR", "tr", "Türkiye", "Turkiye", "TÜRKİYE", "Turkey", " türkiye "])
def test_turkiye_is_found_under_its_usual_names(text: str) -> None:
    assert default_adapters().resolve(text).code == "TR"


@pytest.mark.parametrize("text", ["DE", "Germany", "", None, "Narnia"])
def test_other_jurisdictions_get_the_generic_adapter(text: str | None) -> None:
    assert default_adapters().resolve(text) is GENERIC


def test_turkiye_keeps_its_listed_sources_and_others_get_neutral_ones() -> None:
    adapters = default_adapters()
    assert adapters.resolve("TR").evidence_sources("COMPANY") == EVIDENCE_SOURCES[OrganizationType.COMPANY]
    generic = adapters.resolve("DE").evidence_sources("COMPANY")
    assert not any("MERSİS" in source or "YÖK" in source for source in generic["entity"])


def test_strength_belongs_to_the_kind_not_to_the_provider() -> None:
    assert VerificationSignal(SignalKind.REGISTRY, SignalOutcome.MATCH, "x", "y").strength is SignalStrength.AUTHORITATIVE
    assert VerificationSignal(SignalKind.DNS, SignalOutcome.MATCH, "x", "y").strength is SignalStrength.SUPPORTING
    assert VerificationSignal(SignalKind.EMAIL_DOMAIN, SignalOutcome.MATCH, "x", "y").strength is SignalStrength.SUPPORTING


# ------------------------------------------------------------------ no provider: manual review
def test_without_a_provider_the_registry_signal_is_unavailable_and_a_reviewer_decides() -> None:
    svc = service()
    org = apply(svc)
    assert org["status"] == "PENDING_MANUAL_REVIEW"
    record = automated(svc, org["_id"])
    assert record["outcome"] == "UNAVAILABLE" and record["evidence"]["adapter"] == "TR"
    assert signals(record)["REGISTRY"]["outcome"] == "UNAVAILABLE"


def test_supporting_signals_alone_never_verify() -> None:
    svc = service(probe=Probe(SignalOutcome.MATCH))
    org = apply(svc)  # e-mail domain matches and the DNS challenge is published
    record = automated(svc, org["_id"])
    assert signals(record)["DNS"]["outcome"] == "MATCH" and signals(record)["EMAIL_DOMAIN"]["outcome"] == "MATCH"
    assert record["outcome"] == "UNAVAILABLE" and org["status"] == "PENDING_MANUAL_REVIEW"


# ------------------------------------------------------------------ with a provider
def test_a_registry_match_is_recorded_but_the_authority_still_needs_a_reviewer() -> None:
    register = Registry(SignalOutcome.MATCH)
    svc = service(register)
    org = apply(svc)
    assert register.asked == 1 and org["status"] == "PENDING_MANUAL_REVIEW"
    assert automated(svc, org["_id"])["outcome"] == "ENTITY_MATCHED"
    with pytest.raises(OrganizationStateError):  # the reviewer must still record both checks
        svc.decide_organization(REVIEWER, org["_id"], "APPROVE", entity_verified=True, entity_evidence="register says yes",
                                representative_verified=False, representative_evidence="", note="half")
    assert svc._db[ORGANIZATIONS].find_one({"_id": org["_id"]})["status"] == "PENDING_MANUAL_REVIEW"


def test_a_registry_no_match_is_not_an_automatic_rejection() -> None:
    svc = service(Registry(SignalOutcome.NO_MATCH))
    org = apply(svc)
    assert automated(svc, org["_id"])["outcome"] == "ENTITY_NOT_MATCHED" and org["status"] == "PENDING_MANUAL_REVIEW"


def test_a_failing_provider_falls_back_to_manual_review() -> None:
    svc = service(Registry(fail=True))
    org = apply(svc)
    record = automated(svc, org["_id"])
    assert record["outcome"] == "UNAVAILABLE" and org["status"] == "PENDING_MANUAL_REVIEW"


def test_a_provider_cannot_pass_off_a_weaker_signal_as_a_registry_answer() -> None:
    svc = service(Registry(SignalOutcome.MATCH, kind=SignalKind.DNS))
    org = apply(svc)
    assert automated(svc, org["_id"])["outcome"] == "UNAVAILABLE"


def test_a_provider_for_another_country_is_not_asked() -> None:
    register = Registry(SignalOutcome.MATCH)
    svc = service(register)
    org = apply(svc, jurisdiction="Germany")
    assert register.asked == 0 and automated(svc, org["_id"])["evidence"]["adapter"] == "GENERIC"


# ------------------------------------------------------------------ e-mail domain signal
@pytest.mark.parametrize(("email", "domain", "outcome"), [
    ("alice@uni.example", "uni.example", SignalOutcome.MATCH),
    ("alice@cs.uni.example", "uni.example", SignalOutcome.MATCH),
    ("alice@evil-uni.example", "uni.example", SignalOutcome.NO_MATCH),
    ("alice@uni.example.attacker.example", "uni.example", SignalOutcome.NO_MATCH),
    ("alice@uni.example", None, SignalOutcome.UNAVAILABLE),
    (None, "uni.example", SignalOutcome.UNAVAILABLE),
])
def test_email_domain_signal(email: str | None, domain: str | None, outcome: SignalOutcome) -> None:
    assert email_domain_signal(email, domain).outcome is outcome


def test_an_applicant_outside_the_domain_is_recorded_as_no_match() -> None:
    svc = service()
    org = apply(svc, OUTSIDER)
    assert signals(automated(svc, org["_id"]))["EMAIL_DOMAIN"]["outcome"] == "NO_MATCH"


def test_reverification_asks_the_adapter_again() -> None:
    register = Registry(SignalOutcome.MATCH)
    module._indexes_ready = False
    clock = {"now": datetime.now(UTC)}
    svc = OrganizationService(MemoryDatabase(), clock=lambda: clock["now"], record=lambda *a: None,
                              adapters=default_adapters({"TR": {OrganizationType.UNIVERSITY: register}}),
                              verification_validity=timedelta(days=30))
    org = apply(svc)["_id"]
    svc.decide_organization(REVIEWER, org, "APPROVE", entity_verified=True, entity_evidence="official register entry",
                            representative_verified=True, representative_evidence="confirmed by phone call", note="ok")
    svc.decide_organization(REVIEWER_2, org, "APPROVE", entity_verified=True, entity_evidence="official register entry",
                            representative_verified=True, representative_evidence="confirmed by phone call", note="ok")
    clock["now"] += timedelta(days=31)
    svc.expire_due()
    assert svc.request_reverification(ALICE, org)["status"] == "PENDING_MANUAL_REVIEW"
    assert register.asked == 2
