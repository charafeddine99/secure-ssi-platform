"""WP-33: SMTP delivery and TLS checks against real local sockets (no external network, no real provider).

A throw-away CA signs a certificate for "localhost"; a small SMTP server on 127.0.0.1 speaks EHLO, STARTTLS,
AUTH PLAIN, MAIL, RCPT, DATA and QUIT. The sender is trusted only when the test points SSL_CERT_FILE at that CA,
so every "pass" below went through real certificate and host-name verification.
"""

from __future__ import annotations

import base64
import datetime as dt
import socket
import ssl
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.config.email_settings import EmailSettings
from app.application.ports.email_sender import EmailDeliveryError, OutgoingEmail
from app.infrastructure.email.senders import SmtpEmailSender
from app.tools import tls_check

USER, PASSWORD = "mailer", "local-test-only-password"


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _pki(tmp: Path, *, host: str = "localhost", days: int = 90, valid_from_days: int = -1) -> dict[str, Path]:
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(_name("WP33 Test CA")).issuer_name(_name("WP33 Test CA"))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=400))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder().subject_name(_name(host)).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now + dt.timedelta(days=valid_from_days)).not_valid_after(now + dt.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    paths = {"ca": tmp / "ca.pem", "cert": tmp / "leaf.pem", "key": tmp / "leaf.key"}
    paths["ca"].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    paths["cert"].write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    paths["key"].write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
    return paths


class MiniSmtp:
    """Enough of RFC 5321/3207/4954 for smtplib; one connection at a time, in a thread."""

    def __init__(self, pki: dict[str, Path] | None, *, offer_starttls: bool = True, implicit_tls: bool = False):
        self.received: list[bytes] = []
        self.server_ctx = None
        if pki:
            self.server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.server_ctx.load_cert_chain(pki["cert"], pki["key"])
        self.offer_starttls, self.implicit_tls = offer_starttls and pki is not None, implicit_tls
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                self._session(conn)
            except (OSError, ssl.SSLError):
                pass
            finally:
                conn.close()

    def _session(self, conn) -> None:
        if self.implicit_tls:
            conn = self.server_ctx.wrap_socket(conn, server_side=True)
        f = conn.makefile("rb")
        send = lambda line: conn.sendall(line.encode() + b"\r\n")  # noqa: E731
        send("220 localhost ESMTP test")
        tls = self.implicit_tls
        while True:
            line = f.readline()
            if not line:
                return
            cmd = line.decode().strip()
            verb = cmd.split(" ", 1)[0].upper()
            if verb in {"EHLO", "HELO"}:
                lines = ["250-localhost"] + (["250-STARTTLS"] if self.offer_starttls and not tls else []) + ["250 AUTH PLAIN"]
                for item in lines:
                    send(item)
            elif verb == "STARTTLS":
                send("220 go ahead")
                conn = self.server_ctx.wrap_socket(conn, server_side=True)
                f, tls = conn.makefile("rb"), True
                send = lambda line, c=conn: c.sendall(line.encode() + b"\r\n")  # noqa: E731
            elif verb == "AUTH":
                given = base64.b64decode(cmd.split()[-1]).split(b"\0")
                send("235 ok" if given[1:] == [USER.encode(), PASSWORD.encode()] else "535 bad credentials")
            elif verb in {"MAIL", "RCPT", "RSET", "NOOP"}:
                send("550 no such user" if "refuse@" in cmd else "250 ok")
            elif verb == "DATA":
                send("354 end with .")
                body = b""
                while not body.endswith(b"\r\n.\r\n"):
                    chunk = f.readline()
                    if not chunk:
                        return
                    body += chunk
                self.received.append(body)
                send("250 queued")
            elif verb == "QUIT":
                send("221 bye")
                return
            else:
                send("502 not implemented")

    def close(self) -> None:
        self.sock.close()


def _settings(port: int, security: str, password: str = PASSWORD) -> EmailSettings:
    return EmailSettings(enabled=True, provider="smtp", from_address="no-reply@platform.test", smtp_host="localhost", smtp_port=port,
                         smtp_security=security, smtp_username=USER, smtp_password=password, smtp_timeout_seconds=5)


@pytest.fixture
def pki(tmp_path, monkeypatch):
    paths = _pki(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(paths["ca"]))  # trust the test CA only, as an operator would
    return paths


MESSAGE = OutgoingEmail("holder@platform.test", "Verify your e-mail", "Your code is in the app.")


def test_starttls_delivery_with_a_verified_certificate(pki):
    server = MiniSmtp(pki)
    try:
        SmtpEmailSender(_settings(server.port, "starttls")).send(MESSAGE)
        assert len(server.received) == 1 and b"Verify your e-mail" in server.received[0]
    finally:
        server.close()


def test_implicit_tls_delivery(pki):
    server = MiniSmtp(pki, implicit_tls=True, offer_starttls=False)
    try:
        SmtpEmailSender(_settings(server.port, "tls")).send(MESSAGE)
        assert len(server.received) == 1
    finally:
        server.close()


def test_an_untrusted_certificate_is_refused_and_nothing_is_sent(tmp_path, monkeypatch):
    server = MiniSmtp(_pki(tmp_path))
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("SSL_CERT_FILE", str(_pki(other)["ca"]))  # trusts a different CA than the server's
    try:
        with pytest.raises(EmailDeliveryError) as error:
            SmtpEmailSender(_settings(server.port, "starttls")).send(MESSAGE)
        assert error.value.reason == "smtp_unavailable" and server.received == []
    finally:
        server.close()


def test_a_server_without_starttls_is_refused(pki):
    server = MiniSmtp(pki, offer_starttls=False)
    try:
        with pytest.raises(EmailDeliveryError) as error:
            SmtpEmailSender(_settings(server.port, "starttls")).send(MESSAGE)
        assert error.value.reason == "smtp_tls_not_supported" and server.received == []
    finally:
        server.close()


def test_wrong_credentials_are_reported_as_such(pki):
    server = MiniSmtp(pki)
    try:
        with pytest.raises(EmailDeliveryError) as error:
            SmtpEmailSender(_settings(server.port, "starttls", password="wrong-password-here")).send(MESSAGE)
        assert error.value.reason == "smtp_authentication_failed"
    finally:
        server.close()


def test_a_refused_recipient_is_reported(pki):
    server = MiniSmtp(pki)
    try:
        with pytest.raises(EmailDeliveryError) as error:
            SmtpEmailSender(_settings(server.port, "starttls")).send(OutgoingEmail("refuse@platform.test", "S", "B"))
        assert error.value.reason == "smtp_recipient_refused"
    finally:
        server.close()


def test_an_unreachable_server_is_reported():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(EmailDeliveryError) as error:
        SmtpEmailSender(_settings(port, "starttls")).send(MESSAGE)
    assert error.value.reason == "smtp_unavailable"


# -- tls_check -------------------------------------------------------------------------------------------------


def test_tls_check_passes_a_trusted_starttls_server_and_reports_expiry(pki):
    server = MiniSmtp(pki)
    try:
        result = tls_check.check(f"smtp://localhost:{server.port}", ca_file=str(pki["ca"]))
        assert result.outcome == "PASS" and 85 <= result.days_left <= 90 and "localhost" in result.subject
    finally:
        server.close()


def test_tls_check_warns_before_expiry(tmp_path):
    paths = _pki(tmp_path, days=10)
    server = MiniSmtp(paths, implicit_tls=True)
    try:
        result = tls_check.check(f"smtps://localhost:{server.port}", ca_file=str(paths["ca"]), warn_days=30)
        assert result.outcome == "WARNING" and result.days_left < 30
    finally:
        server.close()


def test_tls_check_fails_an_expired_certificate(tmp_path):
    paths = _pki(tmp_path, days=-1, valid_from_days=-30)
    server = MiniSmtp(paths, implicit_tls=True)
    try:
        result = tls_check.check(f"smtps://localhost:{server.port}", ca_file=str(paths["ca"]))
        assert result.outcome == "FAIL" and "expired" in result.error
    finally:
        server.close()


def test_tls_check_fails_an_untrusted_chain_and_a_wrong_host_name(tmp_path):
    paths = _pki(tmp_path, host="other.example")
    server = MiniSmtp(paths, implicit_tls=True)
    try:
        untrusted = tls_check.check(f"smtps://localhost:{server.port}")
        wrong_host = tls_check.check(f"smtps://localhost:{server.port}", ca_file=str(paths["ca"]))
        assert untrusted.outcome == "FAIL" and "not trusted" in untrusted.error
        assert wrong_host.outcome == "FAIL"
    finally:
        server.close()


def test_tls_check_fails_when_starttls_is_missing(pki):
    server = MiniSmtp(pki, offer_starttls=False)
    try:
        result = tls_check.check(f"smtp://localhost:{server.port}", ca_file=str(pki["ca"]))
        assert result.outcome == "FAIL" and "STARTTLS" in result.error
    finally:
        server.close()


def test_tls_check_refuses_unknown_schemes_and_exit_code_reflects_failures():
    assert tls_check.check("ftp://example.org").outcome == "FAIL"
    assert tls_check.main(["ftp://example.org"]) == 1
