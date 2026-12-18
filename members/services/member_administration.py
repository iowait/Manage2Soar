"""Interactive member administration policy, independent of CSV field selection.

Adapted from the parent project (pietbarber/Manage2Soar #1213) to this fork's
model, where club offices are groups and duty roles are role holdings rather
than flags on the member:

* Member managers may change a member's membership status (checked against
  the status-to-role mappings), but not account fields, offices, groups or
  duty roles. Duty roles are assigned through the role services by each
  role's managers.
* Accounts with authority beyond the club offices are protected: superusers,
  Webmasters, disabled staff, direct permissions, and groups that carry
  permissions or admin access other than the club office groups.
* Identity fields (username, email, legacy username) are protected for staff,
  office holders, duty-role holders and accounts with permissions.
"""

from copy import copy

from django.core.exceptions import ValidationError
from django.db.models import Q

from members.models import RoleMetadata
from members.role_definitions import CANONICAL_ROLES, EXTRA_OFFICE_GROUP_NAMES
from members.services.status_role_reconciliation import plan
from members.utils.membership import get_active_membership_statuses

# Fields a member manager may change on members they can manage.
MANAGED_FIELDS = frozenset({"membership_status"})
# Fields only a superuser may change. "duty_roles" is this fork's admin form
# field for role holdings; offices are changed through "groups".
ACCOUNT_FIELDS = frozenset(
    {
        "is_active",
        "is_staff",
        "is_superuser",
        "groups",
        "user_permissions",
        "password",
        "duty_roles",
    }
)
IDENTITY_FIELDS = frozenset({"username", "email", "legacy_username"})
# Club office groups (every built-in office except Webmasters), by role key.
CLUB_GROUPS = {
    role.key: role.group_name for role in CANONICAL_ROLES if role.key != "webmasters"
} | EXTRA_OFFICE_GROUP_NAMES


def _club_group_q():
    return Q(role_metadata__key__in=CLUB_GROUPS) | Q(
        role_metadata__isnull=True, name__in=CLUB_GROUPS.values()
    )


def can_manage_members(actor):
    return actor.is_active and (
        actor.is_superuser
        or (
            actor.has_perm("members.change_member")
            and actor.groups.filter(
                Q(role_metadata__key="member_managers")
                | Q(name="Member Managers", role_metadata__isnull=True)
            ).exists()
        )
    )


def _authority_groups(member):
    """Groups that carry permissions or admin access."""
    return member.groups.filter(
        Q(permissions__isnull=False) | Q(role_metadata__admin_access=True)
    )


def has_protected_authority(member):
    """Accounts with authority beyond the club offices."""
    return (
        member.is_superuser
        or (member.is_staff and not member.is_active)
        or member.groups.filter(
            Q(role_metadata__key="webmasters") | Q(name="Webmasters")
        ).exists()
        # List groups hold no permissions here, so only authority-bearing
        # groups outside the club offices protect an account.
        or _authority_groups(member).exclude(_club_group_q()).exists()
        or member.user_permissions.exists()
    )


def protected_identity(member):
    return (
        member.is_staff
        or member.is_superuser
        or member.user_permissions.exists()
        or member.groups.filter(_club_group_q()).exists()
        or _authority_groups(member).exists()
        or member.role_holdings.exists()
    )


def restricted_fields(actor, member):
    if actor.is_superuser:
        return frozenset()
    fields = ACCOUNT_FIELDS
    if (
        actor.pk == member.pk
        or not can_manage_members(actor)
        or has_protected_authority(member)
    ):
        fields |= MANAGED_FIELDS
    if protected_identity(member):
        fields |= IDENTITY_FIELDS
    return fields


def validate_changes(actor, member, changes):
    """Validate proposed values against the persisted account before saving."""
    if actor.is_superuser:
        return
    if restricted_fields(actor, member).intersection(changes):
        raise ValidationError("You cannot change these account fields.")
    if "membership_status" not in changes:
        return
    # An inactive account with active membership was disabled independently.
    # Do not allow a trip through an inactive status to clear that suspension.
    if (
        not member.is_active
        and member.membership_status in get_active_membership_statuses()
    ):
        raise ValidationError("A disabled account requires superuser review.")
    proposed = copy(member)
    proposed.membership_status = changes["membership_status"]
    transition = plan(proposed)
    targets = (*transition.grants, *transition.revokes)
    names = dict(
        RoleMetadata.objects.using(member._state.db)
        .filter(group_id__in=[target.group_id for target in targets])
        .values_list("group_id", "group__name")
    )
    if not transition.can_apply or any(
        target.role_key not in CLUB_GROUPS
        or names.get(target.group_id) != CLUB_GROUPS[target.role_key]
        for target in targets
    ):
        raise ValidationError("This membership status requires superuser review.")


def validate_new_member(member):
    """Adding an account must not implicitly assign a mapped role."""
    from siteconfig.models import MembershipStatusRoleMapping

    if (
        MembershipStatusRoleMapping.objects.using(member._state.db)
        .filter(
            membership_status__name=member.membership_status,
            membership_status__is_active=True,
            enabled=True,
        )
        .exists()
    ):
        raise ValidationError(
            "The default membership status grants roles. Contact a superuser."
        )
