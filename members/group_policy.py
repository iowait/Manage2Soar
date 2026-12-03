"""Who may change group settings and group membership.

- Group settings (badge, join policy, managers, mailing list): active
  superusers, and members holding ``members.can_manage_member_roles``
  (Webmasters by default). Editing a group's Django permissions and its admin
  access stays superuser-only.
- Group membership and join/leave requests: the same people for every group,
  plus the group's own managers (its manager group and named managers).
- A named manager who is not a superuser or role manager may only add members
  to a group whose permissions they hold themselves, so managing a list can
  never be used to hand out access the manager does not have.
"""

from members.models import RoleMetadata

ROLE_MANAGER_PERMISSION = "members.can_manage_member_roles"


def _is_active_account(user):
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
    )


def group_settings(group):
    try:
        return group.role_metadata
    except RoleMetadata.DoesNotExist:
        return None


def can_manage_group_settings(user):
    """Superusers and holders of the role-management permission."""
    if not _is_active_account(user):
        return False
    return bool(user.is_superuser or user.has_perm(ROLE_MANAGER_PERMISSION))


def is_named_manager(user, group):
    """Whether the user is one of this group's own managers."""
    if not _is_active_account(user):
        return False
    settings = group_settings(group)
    if settings is None:
        return False
    if settings.managers.filter(pk=user.pk).exists():
        return True
    return bool(
        settings.manager_group_id
        and user.groups.filter(pk=settings.manager_group_id).exists()
    )


def can_manage_group_members(user, group):
    """Whether the user may add or remove members and decide requests."""
    return can_manage_group_settings(user) or is_named_manager(user, group)


def missing_grant_authority(user, group):
    """Return why ``user`` may not add members to ``group``, or ``""``."""
    if not can_manage_group_members(user, group):
        return "You do not manage this group."
    if can_manage_group_settings(user):
        return ""
    settings = group_settings(group)
    if settings is not None and settings.admin_access:
        return "Only administrators may add members to a group with admin access."
    for permission in group.permissions.select_related("content_type"):
        name = f"{permission.content_type.app_label}.{permission.codename}"
        if not user.has_perm(name):
            return (
                "This group grants permissions you do not hold, so only an "
                "administrator may add members to it."
            )
    return ""
