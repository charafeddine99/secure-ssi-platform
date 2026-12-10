"""Check a TLS endpoint the way the platform's clients will use it: chain, host name and expiry.

    python -m app.tools.tls_check https://wallet.example.org
    python -m app.tools.tls_check smtp://smtp.example.org:587        # STARTTLS
    python -m app.tools.tls_check smtps://smtp.example.org:465       # implicit TLS
    python -m app.tools.tls_check mongodb://db.example.org:27017      # direct TLS on the port
    options: --warn-days 30  --ca-file <PEM bundle for a private CA>  --timeout 10

Outcome per target: PASS, WARNING (valid but expires within --warn-days) or FAIL (untrusted chain, wrong host
name, expired, no STARTTLS, unreachable). Exit code 0 only when every target is PASS or WARNING. Verification
uses the system trust store (or --ca-file) with host-name checking on, like ``ssl.create_default_context``;
nothing is ever accepted without verification. Prints no secrets: only certificate subject, issuer and dates.
"""

from __future__ import annotations

import argparse
import json
import smtplib
import socket
import ssl
import sys
import time
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

DEFAULT_PORTS = {"https": 443, "smtp": 587, "smtps": 465, "mongodb": 27017, "tls": 443}


@dataclass
class TlsResult:
    target: str
    outcome: str
    subject: str = ""
    issuer: str = ""
    not_after: str = ""
    days_left: int | None = None
    error: str = ""


def _name(parts) -> str:
    return ", ".join(f"{k}={v}" for rdn in parts or () for k, v in rdn)


def _context(ca_file: str | None) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _peer_certificate(scheme: str, host: str, port: int, context: ssl.SSLContext, timeout: float) -> dict:
    if scheme == "smtp":
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            client.ehlo()
            if not client.has_extn("starttls"):
                raise ConnectionError("server does not offer STARTTLS")
            client.starttls(context=context)
            return client.sock.getpeercert()
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            return tls.getpeercert()


def check(target: str, *, warn_days: int = 30, ca_file: str | None = None, timeout: float = 10.0,
          now: float | None = None) -> TlsResult:
    parts = urlsplit(target)
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        return TlsResult(target, "FAIL", error="use https://, smtp:// (STARTTLS), smtps://, mongodb:// or tls://host:port")
    port = parts.port or DEFAULT_PORTS[scheme]
    try:
        cert = _peer_certificate(scheme, parts.hostname, port, _context(ca_file), timeout)
    except ssl.SSLCertVerificationError as error:
        return TlsResult(target, "FAIL", error=f"certificate not trusted: {error.verify_message}")
    except (ssl.SSLError, smtplib.SMTPException, ConnectionError, OSError) as error:
        return TlsResult(target, "FAIL", error=f"{type(error).__name__}: {error}")
    not_after = cert.get("notAfter", "")
    days = int((ssl.cert_time_to_seconds(not_after) - (now if now is not None else time.time())) // 86400)
    outcome = "FAIL" if days < 0 else "WARNING" if days < warn_days else "PASS"
    return TlsResult(target, outcome, _name(cert.get("subject")), _name(cert.get("issuer")), not_after, days,
                     "certificate expired" if days < 0 else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("targets", nargs="+")
    parser.add_argument("--warn-days", type=int, default=30)
    parser.add_argument("--ca-file")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    results = [check(t, warn_days=args.warn_days, ca_file=args.ca_file, timeout=args.timeout) for t in args.targets]
    print(json.dumps([asdict(r) for r in results], indent=1))
    return 0 if all(r.outcome in {"PASS", "WARNING"} for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
