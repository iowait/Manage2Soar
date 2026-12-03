"""The role system: who holds which duty role, and who is eligible.

A role (Instructor, Tow Pilot, Duty Officer, Assistant Duty Officer,
Commercial Pilot, or one the club adds) keeps its own list of holders
(:class:`members.models.RoleAssignment`). A holder is *eligible* while every
rating the role requires is current; only eligible holders act in the role:
they appear on roster lists, pass role checks and get the role's permissions.
Eligibility is always calculated live, so an expired rating blocks at
midnight without waiting for a job.

Use:

- ``member.instructor`` (and the other built-in role attributes): held and
  eligible today. Assigning ``member.instructor = True`` and saving adds the
  member to the role's list.
- :func:`role_q` to filter members, for example
  ``Member.objects.filter(role_q("towpilot"))``.
- :func:`has_role` and :func:`members_with_role` elsewhere.
- :func:`assign_role` / :func:`remove_role` to change holders with history.
"""

from django.core.cache import cache
from django.db import router, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

# Built-in roles, keyed the same as the member attributes that read them.
BUILTIN_ROLES = (
    # key, name, sort order, badge label, icon, css class
    ("instructor", "Instructor", 10, "Instructor", "bi-mortarboard", "bg-primary"),
    ("towpilot", "Tow Pilot", 20, "Tow Pilot", "bi-airplane", "bg-success"),
    (
        "duty_officer",
        "Duty Officer",
        30,
        "Duty Officer",
        "bi-clipboard-check",
        "bg-warning text-dark",
    ),
    (
        "assistant_duty_officer",
        "Assistant Duty Officer",
        40,
        "Assistant Duty Officer",
        "bi-person-check",
        "bg-info",
    ),
    (
        "commercial_pilot",
        "Commercial Pilot",
        50,
        "Commercial Pilot",
        "bi-ticket-perforated",
        "bg-dark",
    ),
)
ROLE_FLAGS = tuple(key for key, *_rest in BUILTIN_ROLES)

# Site configuration titles that rename built-in roles on screen.
ROLE_TITLE_SETTINGS = {
    "instructor": "instructor_title",
    "towpilot": "towpilot_title",
    "duty_officer": "duty_officer_title",
    "assistant_duty_officer": "assistant_duty_officer_title",
}

_REQUIREMENTS_CACHE_KEY = "members.roles.rating_requirements.v1"


def role_rating_requirements():
    """Map active role keys to the set of rating type ids they require."""
    cached = cache.get(_REQUIREMENTS_CACHE_KEY)
    if cached is not None:
        return cached
    from instructors.models import RoleRatingRequirement

    requirements = {}
    for role_key, rating_id in RoleRatingRequirement.objects.filter(
        role__is_active=True
    ).values_list("role__key", "rating_id"):
        requirements.setdefault(role_key, set()).add(rating_id)
    cache.set(_REQUIREMENTS_CACHE_KEY, requirements, 300)
    return requirements


def clear_requirements_cache():
    cache.delete(_REQUIREMENTS_CACHE_KEY)


def _current_rating_q(on_date, prefix=""):
    return Q(**{f"{prefix}is_qualified": True}) & (
        Q(**{f"{prefix}expiration_date__isnull": True})
        | Q(**{f"{prefix}expiration_date__gte": on_date})
    )


def current_rating_ids(member, rating_ids, on_date=None):
    """The subset of ``rating_ids`` the member holds, current on ``on_date``."""
    if not rating_ids or not member.pk:
        return set()
    from instructors.models import MemberQualification

    on_date = on_date or timezone.localdate()
    return set(
        MemberQualification.objects.filter(
            _current_rating_q(on_date),
            member_id=member.pk,
            qualification_id__in=rating_ids,
            qualification__is_obsolete=False,
        ).values_list("qualification_id", flat=True)
    )


def eligible_subset(member, role_keys, on_date=None):
    """Return the roles in ``role_keys`` whose required ratings are current."""
    role_keys = frozenset(role_keys)
    if not role_keys:
        return role_keys
    requirements = role_rating_requirements()
    needed = set().union(*(requirements.get(key, set()) for key in role_keys))
    if not needed:
        return role_keys
    current = current_rating_ids(member, needed, on_date)
    return frozenset(
        key for key in role_keys if requirements.get(key, set()) <= current
    )


def missing_ratings(member, role_key, on_date=None):
    """Rating types the member lacks (or has lapsed) for ``role_key``."""
    from instructors.models import ClubQualificationType

    required = role_rating_requirements().get(role_key, set())
    if not required:
        return []
    current = current_rating_ids(member, required, on_date)
    return list(
        ClubQualificationType.objects.filter(pk__in=required - current).order_by("name")
    )


def role_q(role_key, prefix="", on_date=None):
    """Q matching members who hold ``role_key`` and are eligible on a date.

    Built from ``Exists`` subqueries, so it combines safely with other
    conditions (two roles in one ``filter`` call) and never duplicates rows.
    ``prefix`` reaches a member through a relation, e.g. ``"pilot__"``.
    """
    from instructors.models import MemberQualification
    from members.models import RoleAssignment

    on_date = on_date or timezone.localdate()
    member_ref = OuterRef(f"{prefix}pk")
    query = Q(
        Exists(
            RoleAssignment.objects.filter(
                member_id=member_ref, role__key=role_key, role__is_active=True
            )
        )
    )
    for rating_id in role_rating_requirements().get(role_key, set()):
        query &= Q(
            Exists(
                MemberQualification.objects.filter(
                    _current_rating_q(on_date),
                    member_id=member_ref,
                    qualification_id=rating_id,
                    qualification__is_obsolete=False,
                )
            )
        )
    return query


def held_role_q(role_key, prefix=""):
    """Q matching members on the role's list, eligible or not."""
    from members.models import RoleAssignment

    return Q(
        Exists(
            RoleAssignment.objects.filter(
                member_id=OuterRef(f"{prefix}pk"),
                role__key=role_key,
                role__is_active=True,
            )
        )
    )


def has_role(user, role_key, on_date=None):
    """Whether an authenticated member holds ``role_key`` and is eligible."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if on_date is None:
        return role_key in user.eligible_role_keys()
    return role_key in eligible_subset(
        user, user.held_role_keys() & {role_key}, on_date
    )


def members_with_role(role_key, on_date=None):
    from members.models import Member

    return Member.objects.filter(role_q(role_key, on_date=on_date))


def _record(event_model, *, member, role, action, actor, source, note=""):
    event_model.objects.create(
        member=member,
        member_username=member.username,
        role=role,
        role_key=role.key,
        action=action,
        actor=actor,
        source=source,
        note=note,
    )


def assign_role(member, role, *, actor=None, source="admin", note=""):
    """Put ``member`` on ``role``'s list (idempotent); returns True if added."""
    from members.models import RoleAssignment, RoleAssignmentEvent

    using = member._state.db or router.db_for_write(type(member), instance=member)
    with transaction.atomic(using=using):
        _, created = RoleAssignment.objects.using(using).get_or_create(
            member=member,
            role=role,
            defaults={"source": source, "assigned_by": actor, "notes": note},
        )
        if created:
            _record(
                RoleAssignmentEvent,
                member=member,
                role=role,
                action=RoleAssignmentEvent.ACTION_ASSIGNED,
                actor=actor,
                source=source,
                note=note,
            )
            if role.key == "instructor":
                _grant_instructor_staff(member)
    member.clear_role_cache()
    return created


def remove_role(member, role, *, actor=None, source="admin", note=""):
    """Take ``member`` off ``role``'s list; returns True if removed."""
    from members.models import RoleAssignment, RoleAssignmentEvent

    using = member._state.db or router.db_for_write(type(member), instance=member)
    with transaction.atomic(using=using):
        deleted, _ = (
            RoleAssignment.objects.using(using)
            .filter(member=member, role=role)
            .delete()
        )
        if deleted:
            _record(
                RoleAssignmentEvent,
                member=member,
                role=role,
                action=RoleAssignmentEvent.ACTION_REMOVED,
                actor=actor,
                source=source,
                note=note,
            )
    member.clear_role_cache()
    return bool(deleted)


def _grant_instructor_staff(member):
    """Instructors have always had admin (staff) access; keep that rule."""
    if member.is_staff or member.is_superuser:
        return
    type(member).objects.filter(pk=member.pk).update(is_staff=True)
    member.is_staff = True


def builtin_role(role_key):
    """Return the built-in role, recreating it if its row was removed."""
    from members.models import Role

    role = Role.objects.filter(key=role_key).first()
    if role is not None:
        return role
    for key, name, sort_order, label, icon, css in BUILTIN_ROLES:
        if key == role_key:
            return Role.objects.create(
                key=key,
                name=name,
                is_builtin=True,
                sort_order=sort_order,
                badge_label=label,
                badge_icon=icon,
                badge_class=css,
            )
    raise ValueError(f"Unknown role: {role_key!r}")


def apply_role_flags(member, changes, *, actor=None):
    """Write pending ``member.<role> = bool`` values to the role lists."""
    for role_key, enabled in changes.items():
        role = builtin_role(role_key)
        if enabled:
            assign_role(member, role, actor=actor)
        else:
            remove_role(member, role, actor=actor)
    member.clear_role_cache()


def role_permission_names(role_keys):
    """``app_label.codename`` permissions granted by the given roles."""
    from members.models import Role

    if not role_keys:
        return set()
    return {
        f"{app_label}.{codename}"
        for app_label, codename in Role.objects.filter(
            key__in=role_keys, is_active=True
        ).values_list("permissions__content_type__app_label", "permissions__codename")
        if app_label and codename
    }


def allowed_role_permissions():
    """Permissions a role may carry: the curated capability registry."""
    from members.role_definitions import CAPABILITY_GRANTS, ROLE_CAPABILITY_GRANTS

    return {
        permission
        for grants in (CAPABILITY_GRANTS, ROLE_CAPABILITY_GRANTS)
        for permissions in grants.values()
        for permission in permissions
    }


def flag_q(flag, prefix=""):
    """Q for a former Member boolean: an office, a role, or a real column."""
    from members.role_definitions import OFFICE_FLAGS

    if flag in OFFICE_FLAGS:
        from members.office_roles import office_q

        return office_q(flag, prefix)
    if flag in ROLE_FLAGS:
        return role_q(flag, prefix)
    return Q(**{f"{prefix}{flag}": True})


# ``limit_choices_to`` callables for foreign keys to Member (eligible holders).
def limit_to_instructors():
    return role_q("instructor")


def limit_to_towpilots():
    return role_q("towpilot")


def limit_to_duty_officers():
    return role_q("duty_officer")


def limit_to_assistant_duty_officers():
    return role_q("assistant_duty_officer")
