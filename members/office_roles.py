"""Office membership helpers.

Club offices (Director, Treasurer, Secretary, Webmaster, Member Manager,
Rostermeister, Safety Officer, Stats Monger) are Django Groups. Membership of
the office Group is the only stored record. Read it with
``member.in_office("director")`` (or :func:`in_office` for any user) and
change it with ``member.set_office(...)`` or :func:`apply_office_flags`.

Use :func:`office_q` wherever code used to filter on the retired boolean
columns, for example ``Member.objects.filter(office_q("member_manager"))``.
"""

from django.contrib.auth.models import Group
from django.db import router, transaction
from django.db.models import Q

from members.role_definitions import (
    DEFAULT_ADMIN_ACCESS_ROLE_KEYS,
    OFFICE_FLAG_ROLE_KEYS,
)
from members.staff_access import sync_member_staff_status


def office_role_key(flag):
    """Return the stable role key for an office flag name."""
    try:
        return OFFICE_FLAG_ROLE_KEYS[flag]
    except KeyError as exc:
        raise ValueError(f"Unknown office flag: {flag!r}") from exc


def office_q(flag, prefix=""):
    """Q object matching members who hold the office named by ``flag``.

    ``prefix`` lets related lookups reuse it, e.g. ``office_q("treasurer",
    "pilot__")``. Combine with ``.distinct()`` when OR-ing several offices.
    """
    return Q(**{f"{prefix}groups__role_metadata__key": office_role_key(flag)})


def office_group(flag, using=None):
    """Return the office Group for ``flag``, or ``None`` if it is missing."""
    return (
        Group.objects.using(using or "default")
        .filter(role_metadata__key=office_role_key(flag))
        .first()
    )


def ensure_office_group(flag, using=None):
    """Return the office Group for ``flag``, recreating it if it is missing.

    Migrations seed every office group. This only matters when the rows were
    removed afterwards (for example a flushed test database); the group and
    its built-in metadata are then recreated with their default settings.
    """
    from members.models import RoleMetadata
    from members.role_definitions import (
        EXTRA_OFFICE_GROUP_NAMES,
        OFFICE_BADGE_DEFAULTS,
        ROLE_BY_KEY,
    )

    using = using or "default"
    group = office_group(flag, using=using)
    if group is not None:
        return group
    key = office_role_key(flag)
    definition = ROLE_BY_KEY.get(key)
    group_name = definition.group_name if definition else EXTRA_OFFICE_GROUP_NAMES[key]
    sort_order = definition.sort_order if definition else 70
    show, label, icon, css = OFFICE_BADGE_DEFAULTS[key]
    with transaction.atomic(using=using):
        group, _ = Group.objects.using(using).get_or_create(name=group_name)
        if RoleMetadata.objects.using(using).filter(group=group).exists():
            raise Group.DoesNotExist(
                f"Group {group_name!r} already has role metadata with a key "
                f"other than {key!r}; cannot use it for the {flag!r} office."
            )
        RoleMetadata.objects.using(using).create(
            group=group,
            key=key,
            display_name=group_name,
            is_builtin=True,
            is_protected=True,
            is_system_managed=True,
            is_assignable=True,
            mailing_list_eligible=True,
            sort_order=sort_order,
            kind=RoleMetadata.KIND_OFFICE,
            show_badge=show,
            badge_label=label,
            badge_icon=icon,
            badge_class=css,
            admin_access=key in DEFAULT_ADMIN_ACCESS_ROLE_KEYS,
        )
    return group


def apply_office_flags(member, changes, *, actor=None):
    """Write pending office flag values as group membership.

    ``changes`` maps office flag names to booleans. Granting records a manual
    provenance row; revoking removes every manual and legacy reason for the
    office and the membership itself, so the member no longer holds it.
    Status-owned memberships are left to status reconciliation.
    """
    from members.models import Member, MemberRoleAssignment
    from members.role_audit import internal_group_write_scope
    from members.services.role_assignments import (
        _set_manual_role_internal,
        delete_role_assignments,
    )

    using = member._state.db or router.db_for_write(Member, instance=member)
    with transaction.atomic(using=using):
        for flag, enabled in changes.items():
            if enabled:
                group = ensure_office_group(flag, using=using)
            else:
                group = office_group(flag, using=using)
                if group is None:
                    continue
            if enabled:
                # A manual row keeps the office if a status rule that also
                # added the member is later removed.
                has_manual = (
                    MemberRoleAssignment.objects.using(using)
                    .filter(member_id=member.pk, group_id=group.pk, source="manual")
                    .exists()
                )
                if not has_manual:
                    _set_manual_role_internal(
                        member, group, enabled=True, actor=actor, source_key="admin"
                    )
                continue
            removable = MemberRoleAssignment.objects.using(using).filter(
                member_id=member.pk,
                group_id=group.pk,
                source__in=("manual", "legacy"),
            )
            delete_role_assignments(removable, actor=actor)
            still_owned = (
                MemberRoleAssignment.objects.using(using)
                .filter(member_id=member.pk, group_id=group.pk)
                .exists()
            )
            if not still_owned:
                with internal_group_write_scope():
                    member.groups.db_manager(using).remove(group.pk)
    member.clear_office_cache()
    sync_member_staff_status(member)


def in_office(user, office):
    """Whether an authenticated member belongs to the office group ``office``.

    ``office`` is an office name as used by :func:`office_q`.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return user.in_office(office)
