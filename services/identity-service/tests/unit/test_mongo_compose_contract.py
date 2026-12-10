from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4]


def test_compose_connects_identity_service_to_healthy_mongodb() -> None:
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(
        encoding="utf-8"
    )

    assert "IDENTITY_MONGO_ENABLED:" in compose
    assert "IDENTITY_MONGO_URI:" in compose
    assert "MAX_REVOCATION_REQUEST_BYTES:" in compose
    assert "MAX_PRESENTATION_REQUEST_BYTES:" in compose
    assert "IDENTITY_KMS_ENABLED_PROVIDERS:" in compose
    assert "IDENTITY_KMS_DEFAULT_PROVIDER:" in compose
    assert "IDENTITY_KMS_REMOTE_BASE_URL:" in compose
    assert "IDENTITY_KMS_REMOTE_AUTH_TOKEN:" in compose
    assert "IDENTITY_KMS_TLS_VERIFY:" in compose
    assert "IDENTITY_KMS_RECONCILIATION_ENABLED:" in compose
    assert "IDENTITY_KMS_RECONCILIATION_LEASE_SECONDS:" in compose
    assert "mongodb:\n        condition: service_healthy" in compose
    assert "MONGO_APP_USERNAME:" in compose
    assert "MONGO_APP_PASSWORD:" in compose
    assert (
        "./infrastructure/mongodb/init-application-user.js:"
        "/docker-entrypoint-initdb.d/10-application-user.js:ro"
    ) in compose


def test_examples_include_mongo_settings_without_real_secrets() -> None:
    root_example = (PROJECT_ROOT / ".env.example").read_text(
        encoding="utf-8"
    )
    service_example = (
        PROJECT_ROOT / "services" / "identity-service" / ".env.example"
    ).read_text(encoding="utf-8")

    assert "IDENTITY_MONGO_ENABLED=true" in root_example
    assert "MAX_REVOCATION_REQUEST_BYTES=4096" in root_example
    assert "MAX_PRESENTATION_REQUEST_BYTES=69632" in root_example
    assert "MONGO_APP_PASSWORD=change-me-app" in root_example
    assert "IDENTITY_MONGO_ENABLED=false" in service_example
    assert "MAX_REVOCATION_REQUEST_BYTES=4096" in service_example
    assert "MAX_PRESENTATION_REQUEST_BYTES=69632" in service_example
    assert "IDENTITY_TEST_MONGODB_URI=" in service_example


def test_every_compose_service_drops_capabilities_and_blocks_privilege_gain() -> None:
    """TASK 35 (KICS): data services are hardened like the application services."""
    import yaml

    compose = yaml.safe_load(
        (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    )
    for name, service in compose["services"].items():
        assert service.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in service.get("security_opt", []), name
    entrypoint_caps = {"CHOWN", "SETUID", "SETGID"}
    assert set(compose["services"]["redis"]["cap_add"]) == entrypoint_caps
    assert set(compose["services"]["mongodb"]["cap_add"]) == entrypoint_caps | {"DAC_OVERRIDE"}


def test_every_third_party_image_is_pinned_by_digest() -> None:
    """TASK 32 / WP-33: a moving tag cannot silently change what runs; updating a digest is a reviewed commit."""
    import re

    pinned = re.compile(r"^[a-z0-9./_-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    images = re.findall(r"^\s+image:\s*(\S+)\s*$", compose, re.M)
    assert images, "compose names no third-party image"
    assert [image for image in images if not pinned.fullmatch(image)] == []
    dockerfiles = [*PROJECT_ROOT.glob("services/*/Dockerfile"), PROJECT_ROOT / "apps" / "web" / "Dockerfile"]
    bases = [
        line.split()[1]
        for path in dockerfiles
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("FROM ")
    ]
    assert len(bases) >= 6
    assert [base for base in bases if not pinned.fullmatch(base)] == []
