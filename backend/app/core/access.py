from app.auth.models import User
from app.core.rbac import ADMIN_ROLE_NAME, has_permission


def is_org_admin(user: User) -> bool:
    if has_permission(user.permission_values, "admin_panel:access"):
        return True
    # Only the active role counts (permission_values already narrows the same
    # way): an admin who switched to member must lose the admin shortcuts too.
    # getattr: callers also pass user-like stand-ins with no active role.
    active_role_id = getattr(user, "active_role_id", None)
    roles = user.roles
    if active_role_id:
        roles = [role for role in roles if role.id == active_role_id]
    return any(role.name == ADMIN_ROLE_NAME for role in roles)
