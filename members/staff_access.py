"""Admin (staff) access comes from the group table.

A member may enter the Django admin when they are a superuser, or belong to
at least one group whose settings have "Admin access" ticked. Nothing else
grants or keeps it: the built-in defaults only seed the group settings when
a club is first set up (see ``DEFAULT_ADMIN_ACCESS_ROLE_KEYS``), and from
then on the table is the only source.
"""

from django.db.models import Exists, OuterRef, Q


def _admin_group_exists(member_model):
    through = member_model.groups.through
    return Exists(
        through.objects.filter(
            member_id=OuterRef("pk"), group__role_metadata__admin_access=True
        )
    )


def staff_access_changes(queryset=None):
    """Return ``(gaining, losing)`` querysets for ``queryset`` (all members).

    ``gaining`` holds members whose ``is_staff`` is off but should be on;
    ``losing`` holds members whose ``is_staff`` is on but should be off.
    """
    from members.models import Member

    if queryset is None:
        queryset = Member.objects.all()
    annotated = queryset.annotate(_admin_group=_admin_group_exists(Member))
    should = Q(is_superuser=True) | Q(_admin_group=True)
    gaining = annotated.filter(should, is_staff=False)
    losing = annotated.filter(is_staff=True).exclude(should)
    return gaining, losing


def sync_staff_status(queryset=None):
    """Make ``is_staff`` match the group table; returns ``(gained, lost)`` ids."""
    from members.models import Member

    gaining, losing = staff_access_changes(queryset)
    gained = list(gaining.values_list("pk", flat=True))
    lost = list(losing.values_list("pk", flat=True))
    if gained:
        Member.objects.filter(pk__in=gained).update(is_staff=True)
    if lost:
        Member.objects.filter(pk__in=lost).update(is_staff=False)
    return gained, lost


def sync_member_staff_status(member):
    """Update one member's ``is_staff`` (in the database and in memory)."""
    from members.models import Member

    if not member.pk:
        return
    sync_staff_status(Member.objects.filter(pk=member.pk))
    member.is_staff = (
        Member.objects.filter(pk=member.pk).values_list("is_staff", flat=True).first()
        or False
    )
