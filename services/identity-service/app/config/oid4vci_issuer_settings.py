"""The OpenID4VCI Credential Issuer Identifier.

OID4VCI 1.0 names the issuer by an https URL. Wallets fetch
``<identifier>/.well-known/openid-credential-issuer`` from it, and every key proof is bound to
it: a ``jwt`` proof carries it as ``aud`` and an ``ldp_vp`` proof as ``domain``. Before this
setting existed the identifier was always ``http://localhost:8001``, in every environment.

* ``IDENTITY_OID4VCI_CREDENTIAL_ISSUER`` sets it (no query, fragment or trailing slash).
* Development environments without it keep ``http://localhost:8001``.
* Production-like environments must set it, to an https URL whose host is reachable from
  outside the Compose network; anything else stops the service from issuing.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.config.environment_policy import is_production_like
from app.config.public_origin_settings import reachable_from_a_phone
from app.domain.persistence import PersistenceConfigurationError

DEVELOPMENT_CREDENTIAL_ISSUER = "http://localhost:8001"
ENV_NAME = "IDENTITY_OID4VCI_CREDENTIAL_ISSUER"


@dataclass(frozen=True)
class Oid4vciIssuerSettings:
    credential_issuer: str


def load_oid4vci_issuer_settings(
    environ: Mapping[str, str] | None = None,
) -> Oid4vciIssuerSettings:
    values = os.environ if environ is None else environ
    production = is_production_like(values.get("IDENTITY_ENVIRONMENT", "development"))
    raw = values.get(ENV_NAME, "").strip()
    if not raw:
        if production:
            raise PersistenceConfigurationError(
                f"{ENV_NAME} must be set in a production-like environment."
            )
        return Oid4vciIssuerSettings(credential_issuer=DEVELOPMENT_CREDENTIAL_ISSUER)

    identifier = raw.rstrip("/")
    parts = urlsplit(identifier)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.query
        or parts.fragment
        or "@" in parts.netloc
    ):
        raise PersistenceConfigurationError(
            f"{ENV_NAME} must be an absolute http(s) URL without credentials, query or fragment."
        )
    if production:
        if parts.scheme != "https":
            raise PersistenceConfigurationError(
                f"A production-like {ENV_NAME} must use HTTPS."
            )
        if not reachable_from_a_phone(identifier):
            raise PersistenceConfigurationError(
                f"A production-like {ENV_NAME} must name a host reachable from outside this host."
            )
    return Oid4vciIssuerSettings(credential_issuer=identifier)
