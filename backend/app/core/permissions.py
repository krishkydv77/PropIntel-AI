"""RBAC (role -> permissions) and ABAC (attribute rules) for PropIntel AI."""
ALL_PERMISSIONS = [
    "org:settings", "users:read", "users:manage", "roles:read", "billing:read", "billing:manage",
    "properties:read", "properties:write", "sources:read", "sources:manage", "imports:read", "imports:create",
    "imports:manage", "conflicts:read", "conflicts:resolve", "conflicts:assign", "entities:read", "entities:manage",
    "documents:read", "documents:write", "rag:query", "agents:run", "agents:read", "agents:approve",
    "review:read", "review:manage", "approvals:read", "approvals:decide", "analytics:read", "reports:export",
    "audit:read", "audit:export", "governance:manage", "mcp:use", "system:admin",
]

_READ = ["properties:read", "sources:read", "imports:read", "conflicts:read", "entities:read", "documents:read",
         "rag:query", "agents:read", "review:read", "approvals:read", "analytics:read"]

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "super_admin": set(ALL_PERMISSIONS),
    "org_admin": set(ALL_PERMISSIONS) - {"system:admin"},
    "data_admin": set(_READ) | {"properties:write", "sources:manage", "imports:create", "imports:manage",
                                "conflicts:resolve", "conflicts:assign", "entities:manage", "documents:write",
                                "agents:run", "review:manage", "reports:export", "mcp:use", "audit:read"},
    "analyst": set(_READ) | {"imports:create", "documents:write", "agents:run", "reports:export", "mcp:use"},
    "reviewer": set(_READ) | {"conflicts:resolve", "review:manage", "approvals:decide", "agents:approve", "entities:manage"},
    "viewer": set(_READ) - {"agents:read"},
}
ROLES = list(ROLE_PERMISSIONS)
ROLE_RANK = {"viewer": 0, "reviewer": 1, "analyst": 1, "data_admin": 2, "org_admin": 3, "super_admin": 4}


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())


# ---- ABAC 
def allowed_cities(attributes: dict | None) -> list[str] | None:
    """Membership attribute `cities` limits which properties a member may see. None = unrestricted."""
    cities = (attributes or {}).get("cities")
    return [c.lower() for c in cities] if cities else None


def can_access_city(attributes: dict | None, city: str | None) -> bool:
    ac = allowed_cities(attributes)
    return ac is None or (city or "").lower() in ac


def can_decide_approval(actor_id: str, requested_by: str) -> bool:
    """Separation of duties: nobody approves their own request."""
    return actor_id != requested_by


def can_assign_role(actor_role: str, target_role: str) -> bool:
    """Admins can only grant roles that do not exceed their own rank; super_admin only by super_admin."""
    if target_role == "super_admin":
        return actor_role == "super_admin"
    return ROLE_RANK.get(actor_role, 0) >= ROLE_RANK.get(target_role, 99)
