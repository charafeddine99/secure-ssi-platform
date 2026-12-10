from collections.abc import Iterable
from enum import StrEnum
from types import MappingProxyType

from app.domain.exceptions import InvalidRoleError


class Role(StrEnum):
    ADMIN = "admin"
    ISSUER = "issuer"
    VERIFIER = "verifier"
    HOLDER = "holder"
    # P-02 platform duties. ADMIN stays the platform administrator; these two hold one duty each.
    TRUST_REVIEWER = "trust_reviewer"
    PLATFORM_AUDITOR = "platform_auditor"


#: Platform staff. They run or oversee the platform and are never members of an organization on it.
PLATFORM_ROLES = frozenset({Role.ADMIN, Role.TRUST_REVIEWER, Role.PLATFORM_AUDITOR})


class Permission(StrEnum):
    AUTH_SELF_READ = "auth:self:read"
    CREDENTIALS_REVOKE = "credentials:revoke"
    CREDENTIALS_SIGN = "credentials:sign"
    CREDENTIALS_VALIDATE = "credentials:validate"
    CREDENTIALS_VERIFY = "credentials:verify"
    PRESENTATIONS_CREATE = "presentations:create"
    PRESENTATIONS_READ = "presentations:read"
    PRESENTATIONS_VERIFY = "presentations:verify"
    PRESENTATIONS_RECONCILE = "presentations:reconcile"
    WALLETS_CREATE = "wallets:create"
    WALLETS_READ = "wallets:read"
    WALLETS_CREDENTIALS_READ = "wallets:credentials:read"
    WALLETS_BACKUP = "wallets:backup"
    WALLETS_RESTORE = "wallets:restore"
    PRESENTATION_CHALLENGES_CREATE = "presentation-challenges:create"
    PRESENTATION_CHALLENGES_READ = "presentation-challenges:read"
    WALLET_KEY_CREATE = "wallet:key:create"
    WALLET_KEY_READ = "wallet:key:read"
    WALLET_KEY_ROTATE = "wallet:key:rotate"
    WALLET_KEY_SUSPEND = "wallet:key:suspend"
    WALLET_KEY_RESUME = "wallet:key:resume"
    WALLET_KEY_COMPROMISE = "wallet:key:compromise"
    WALLET_KEY_REVOKE = "wallet:key:revoke"
    WALLET_KEY_DESTROY = "wallet:key:destroy"
    WALLET_KEY_RECONCILE = "wallet:key:reconcile"
    ADMIN_KEY_RECONCILE = "admin:key:reconcile"
    ADMIN_OPERATIONS_READ = "admin:operations:read"
    ADMIN_USERS_READ = "admin:users:read"
    ADMIN_USERS_WRITE = "admin:users:write"
    ADMIN_BACKUP_READ = "admin:backup:read"
    ADMIN_BACKUP_WRITE = "admin:backup:write"
    ADMIN_INCIDENTS_WRITE = "admin:incidents:write"
    TRUST_REGISTRY_READ = "trust-registry:read"
    TRUST_REGISTRY_WRITE = "trust-registry:write"
    # Platform trust review of organizations and their issuer/verifier capabilities.
    TRUST_REVIEW_DECIDE = "trust-review:decide"
    # Read-only access to the platform audit trail. Nothing grants a write to audit records.
    PLATFORM_AUDIT_READ = "platform-audit:read"


_ROLE_PERMISSIONS = MappingProxyType(
    {
        # Listed one by one, so a new permission reaches no role by accident.
        # Administrators run the platform: they do not revoke credentials, hold
        # wallets or present credentials.
        Role.ADMIN: frozenset(
            {
                Permission.AUTH_SELF_READ,
                Permission.ADMIN_KEY_RECONCILE,
                Permission.ADMIN_OPERATIONS_READ,
                Permission.ADMIN_USERS_READ,
                Permission.ADMIN_USERS_WRITE,
                Permission.ADMIN_BACKUP_READ,
                Permission.ADMIN_BACKUP_WRITE,
                Permission.ADMIN_INCIDENTS_WRITE,
                Permission.TRUST_REGISTRY_READ,
                Permission.TRUST_REGISTRY_WRITE,
                Permission.TRUST_REVIEW_DECIDE,
                Permission.PLATFORM_AUDIT_READ,
                Permission.CREDENTIALS_VALIDATE,
                Permission.CREDENTIALS_VERIFY,
                Permission.PRESENTATIONS_READ,
                Permission.PRESENTATIONS_RECONCILE,
                Permission.WALLET_KEY_READ,
                Permission.WALLET_KEY_COMPROMISE,
                Permission.WALLET_KEY_DESTROY,
                Permission.WALLET_KEY_RECONCILE,
            }
        ),
        # Reviews organization applications and capability requests; never for an organization it belongs
        # to or applied for (OrganizationService._not_involved). No user, backup or key administration.
        Role.TRUST_REVIEWER: frozenset(
            {
                Permission.AUTH_SELF_READ,
                Permission.TRUST_REVIEW_DECIDE,
                Permission.TRUST_REGISTRY_READ,
            }
        ),
        # Reads the audit trail and the trust registry; changes nothing.
        Role.PLATFORM_AUDITOR: frozenset(
            {
                Permission.AUTH_SELF_READ,
                Permission.PLATFORM_AUDIT_READ,
                Permission.TRUST_REGISTRY_READ,
            }
        ),
        Role.ISSUER: frozenset(
            {
                Permission.AUTH_SELF_READ,
                Permission.CREDENTIALS_SIGN,
                Permission.CREDENTIALS_VALIDATE,
                Permission.CREDENTIALS_VERIFY,
                Permission.CREDENTIALS_REVOKE,
                Permission.TRUST_REGISTRY_READ,
            }
        ),
        Role.VERIFIER: frozenset(
            {
                Permission.CREDENTIALS_VALIDATE,
                Permission.CREDENTIALS_VERIFY,
                Permission.AUTH_SELF_READ,
                Permission.PRESENTATIONS_READ,
                Permission.PRESENTATIONS_VERIFY,
                Permission.PRESENTATION_CHALLENGES_CREATE,
                Permission.PRESENTATION_CHALLENGES_READ,
            }
        ),
        Role.HOLDER: frozenset(
            {
                Permission.AUTH_SELF_READ,
                Permission.PRESENTATIONS_CREATE,
                Permission.PRESENTATIONS_READ,
                Permission.WALLETS_CREATE,
                Permission.WALLETS_READ,
                Permission.WALLETS_CREDENTIALS_READ,
                Permission.WALLETS_BACKUP,
                Permission.WALLETS_RESTORE,
                Permission.PRESENTATION_CHALLENGES_READ,
                Permission.WALLET_KEY_CREATE,
                Permission.WALLET_KEY_READ,
                Permission.WALLET_KEY_ROTATE,
                Permission.WALLET_KEY_SUSPEND,
                Permission.WALLET_KEY_RESUME,
                Permission.WALLET_KEY_REVOKE,
            }
        ),
    }
)


def normalize_roles(values: Iterable[Role | str]) -> tuple[Role, ...]:
    normalized: set[Role] = set()
    for value in values:
        try:
            normalized.add(value if isinstance(value, Role) else Role(value))
        except ValueError as error:
            raise InvalidRoleError("Role is outside the local allowlist.") from error
    return tuple(role for role in Role if role in normalized)


def permissions_for_roles(
    roles: Iterable[Role | str],
) -> tuple[Permission, ...]:
    normalized = normalize_roles(roles)
    permissions = set().union(
        *(_ROLE_PERMISSIONS[role] for role in normalized),
    )
    return tuple(
        permission
        for permission in Permission
        if permission in permissions
    )
