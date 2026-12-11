"""Country adapters for organization verification (STEP 3).

An adapter knows, for one jurisdiction, which official sources prove that an organization exists and that the
applicant may act for it, and which automated registry providers (if any) can be asked. The automated step
collects *signals* from it:

- ``REGISTRY`` signals come from an official register through a configured provider. They are the only
  authoritative kind, and they speak only about the entity, never about the applicant's authority.
- ``DNS`` and ``EMAIL_DOMAIN`` signals are supporting only. Owning a domain or writing from it proves neither
  that the organization exists nor that the person may represent it.

No signal decides on its own. Whatever the signals say, the application goes to PENDING_MANUAL_REVIEW and a
trust reviewer records both checks; the signals are kept in the Verification Record for that reviewer. With
no provider configured for a country (the default everywhere: no registry contract exists yet), the registry
signal is UNAVAILABLE and the reviewer checks the listed sources by hand.

A provider is code the platform owner adds after agreeing access with the register (for Türkiye e.g. MERSİS
or YÖK). Nothing here calls the network by itself.
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from app.domain.organization import EVIDENCE_SOURCES, OrganizationType

_LOGGER = logging.getLogger(__name__)


class SignalKind(StrEnum):
    REGISTRY = "REGISTRY"
    DNS = "DNS"
    EMAIL_DOMAIN = "EMAIL_DOMAIN"


class SignalStrength(StrEnum):
    AUTHORITATIVE = "AUTHORITATIVE"  # an official register, about the entity only
    SUPPORTING = "SUPPORTING"  # never enough on its own


class SignalOutcome(StrEnum):
    MATCH = "MATCH"
    NO_MATCH = "NO_MATCH"
    UNAVAILABLE = "UNAVAILABLE"  # not configured, not answered, or not applicable


#: The strength of each kind is fixed here, not chosen by a provider.
STRENGTH = {SignalKind.REGISTRY: SignalStrength.AUTHORITATIVE, SignalKind.DNS: SignalStrength.SUPPORTING,
            SignalKind.EMAIL_DOMAIN: SignalStrength.SUPPORTING}


@dataclass(frozen=True)
class VerificationSignal:
    kind: SignalKind
    outcome: SignalOutcome
    source: str
    detail: str

    @property
    def strength(self) -> SignalStrength:
        return STRENGTH[self.kind]

    def as_record(self) -> dict[str, str]:
        return {"kind": self.kind.value, "strength": self.strength.value, "outcome": self.outcome.value,
                "source": self.source, "detail": self.detail}


class RegistryProvider(Protocol):
    """An automated lookup in one official register. Implementations must not raise for "not found"."""

    name: str

    def lookup(self, organization: Mapping[str, Any]) -> VerificationSignal: ...


class DomainProbe(Protocol):
    """Checks that the organization's official domain publishes the platform's challenge (e.g. DNS TXT)."""

    def check(self, organization: Mapping[str, Any]) -> VerificationSignal: ...


_GENERIC_SOURCES: dict[str, tuple[str, ...]] = {
    "entity": ("The official register that applies to the organization's legal form in its country",),
    "representative": ("A signed letter of authority, confirmed through an independent official channel",),
}


@dataclass(frozen=True)
class CountryAdapter:
    code: str  # ISO 3166-1 alpha-2, or "GENERIC" for the fallback
    name: str
    aliases: frozenset[str] = frozenset()
    sources: Mapping[OrganizationType, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)
    providers: Mapping[OrganizationType, RegistryProvider] = field(default_factory=dict)

    def evidence_sources(self, organization_type: str) -> Mapping[str, tuple[str, ...]]:
        try:
            kind = OrganizationType(organization_type)
        except ValueError:
            kind = OrganizationType.OTHER_INSTITUTION
        return self.sources.get(kind) or self.sources.get(OrganizationType.OTHER_INSTITUTION) or _GENERIC_SOURCES

    def registry_signal(self, organization: Mapping[str, Any]) -> VerificationSignal:
        try:
            kind = OrganizationType(organization.get("organizationType"))
        except ValueError:
            kind = OrganizationType.OTHER_INSTITUTION
        provider = self.providers.get(kind)
        if provider is None:
            return VerificationSignal(SignalKind.REGISTRY, SignalOutcome.UNAVAILABLE, f"{self.name} adapter",
                                      "No automated registry provider is configured for this country and "
                                      "organization type; check the listed sources by hand.")
        try:
            answer = provider.lookup(organization)
        except Exception as error:  # noqa: BLE001 - a provider failure must fall back to manual review
            _LOGGER.warning("Registry provider %s failed (%s)", provider.name, type(error).__name__)
            return VerificationSignal(SignalKind.REGISTRY, SignalOutcome.UNAVAILABLE, provider.name,
                                      "The registry provider did not answer; check by hand.")
        if answer.kind is not SignalKind.REGISTRY:  # a provider cannot claim to be something else
            return VerificationSignal(SignalKind.REGISTRY, SignalOutcome.UNAVAILABLE, provider.name,
                                      "The registry provider gave an invalid answer; check by hand.")
        return answer


def _key(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.strip().casefold().replace("ı", "i"))
    return "".join(ch for ch in folded if ch.isalnum())


class AdapterRegistry:
    """Finds the adapter for a free-text jurisdiction; unknown jurisdictions get the generic one."""

    def __init__(self, adapters: Iterable[CountryAdapter], fallback: CountryAdapter) -> None:
        self._fallback = fallback
        self._by_key: dict[str, CountryAdapter] = {}
        for adapter in adapters:
            for alias in {adapter.code, adapter.name, *adapter.aliases}:
                self._by_key[_key(alias)] = adapter

    def resolve(self, jurisdiction: str | None) -> CountryAdapter:
        return self._by_key.get(_key(jurisdiction or ""), self._fallback)


TURKIYE = CountryAdapter(
    code="TR", name="Türkiye",
    aliases=frozenset({"Turkiye", "Turkey", "Türkiye Cumhuriyeti", "Republic of Türkiye", "Republic of Turkey", "TUR"}),
    sources=EVIDENCE_SOURCES,
)
GENERIC = CountryAdapter(code="GENERIC", name="Other jurisdiction",
                         sources={OrganizationType.OTHER_INSTITUTION: _GENERIC_SOURCES})


def default_adapters(providers: Mapping[str, Mapping[OrganizationType, RegistryProvider]] | None = None,
                     ) -> AdapterRegistry:
    """The built-in adapters. ``providers`` (by country code) is where an owner-approved provider is plugged in."""
    providers = providers or {}
    turkiye = CountryAdapter(code=TURKIYE.code, name=TURKIYE.name, aliases=TURKIYE.aliases, sources=TURKIYE.sources,
                             providers=providers.get("TR", {}))
    return AdapterRegistry([turkiye], GENERIC)


def email_domain_signal(applicant_email: str | None, official_domain: str | None) -> VerificationSignal:
    """Supporting only: is the applicant's sign-in address under the organization's stated official domain?"""
    source = "applicant e-mail domain"
    if not applicant_email or "@" not in applicant_email or not official_domain:
        return VerificationSignal(SignalKind.EMAIL_DOMAIN, SignalOutcome.UNAVAILABLE, source,
                                  "No official domain or applicant address to compare.")
    domain = applicant_email.rsplit("@", 1)[1].strip().casefold().rstrip(".")
    official = official_domain.strip().casefold().rstrip(".")
    matched = domain == official or domain.endswith("." + official)
    return VerificationSignal(
        SignalKind.EMAIL_DOMAIN, SignalOutcome.MATCH if matched else SignalOutcome.NO_MATCH, source,
        ("The applicant signs in under the stated domain. This is not proof of the organization or of authority."
         if matched else "The applicant's address is not under the stated domain."))


def domain_signal(probe: DomainProbe | None, organization: Mapping[str, Any]) -> VerificationSignal:
    if probe is None or not organization.get("officialDomain"):
        return VerificationSignal(SignalKind.DNS, SignalOutcome.UNAVAILABLE, "domain control check",
                                  "No domain control check is configured.")
    try:
        answer = probe.check(organization)
    except Exception as error:  # noqa: BLE001 - supporting only; a failure changes nothing
        _LOGGER.warning("Domain control check failed (%s)", type(error).__name__)
        return VerificationSignal(SignalKind.DNS, SignalOutcome.UNAVAILABLE, "domain control check",
                                  "The domain control check did not answer.")
    if answer.kind is not SignalKind.DNS:
        return VerificationSignal(SignalKind.DNS, SignalOutcome.UNAVAILABLE, "domain control check",
                                  "The domain control check gave an invalid answer.")
    return answer
