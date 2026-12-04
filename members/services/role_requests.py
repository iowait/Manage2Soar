"""Members taking on, giving up and asking for roles from their profile.

Each role has a joining rule (``Role.join_policy``):

- managers assign it (the default): only managers change the holders;
- members ask: a member asks to hold or give up the role and one of the
  role's managers approves or declines;
- members take it on themselves: a member takes the role on or gives it up
  directly. A role that grants permissions is never self-service.

In every case a member must hold every qualification the role requires
before taking it on or asking for it, and approving a request re-checks the
qualifications, so approval never skips them.

A role's managers are its manager group and named managers, plus superusers
and holders of ``members.can_manage_member_roles`` (Webmasters). A named
manager who is not one of the latter may only approve a request for a role
whose permissions they hold themselves.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from members.group_policy import can_manage_group_settings
from members.models import (
    Member,
    Role,
    RoleAssignment,
    RoleAssignmentEvent,
    RoleRequest,
)
from members.roles import _record, assign_role, missing_ratings, remove_role
from members.utils.membership import is_active_member


def _is_active_account(user):
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
    )


def is_named_role_manager(user, role):
    if not _is_active_account(user):
        return False
    if role.managers.filter(pk=user.pk).exists():
        return True
    return bool(
        role.manager_group_id and user.groups.filter(pk=role.manager_group_id).exists()
    )


def can_manage_role(user, role):
    """Whether the user may decide requests for this role."""
    return can_manage_group_settings(user) or is_named_role_manager(user, role)


def missing_role_grant_authority(user, role):
    """Return why ``user`` may not add holders to ``role``, or ``""``."""
    if not can_manage_role(user, role):
        return "You do not manage this role."
    if can_manage_group_settings(user):
        return ""
    if role.key == "instructor":
        return "Only an administrator may approve the Instructor role."
    for permission in role.permissions.select_related("content_type"):
        name = f"{permission.content_type.app_label}.{permission.codename}"
        if not user.has_perm(name):
            return (
                "This role grants permissions you do not hold, so only an "
                "administrator may approve it."
            )
    return ""


def is_self_service_role(role):
    return (
        role.is_active
        and role.join_policy == Role.JOIN_OPEN
        and not role.permissions.exists()
    )


def _holds(member, role):
    return RoleAssignment.objects.filter(member=member, role=role).exists()


def _require_active(member):
    if not is_active_member(member):
        raise PermissionDenied("Only active members can change their roles.")


def _missing_text(missing):
    return ", ".join(q.name for q in missing)


def _require_qualified(member, role):
    missing = missing_ratings(member, role.key)
    if missing:
        raise ValidationError(
            f"{role.name} needs these qualifications first: "
            f"{_missing_text(missing)}."
        )


def pending_request(member, role):
    return RoleRequest.objects.filter(
        member=member, role=role, status=RoleRequest.STATUS_PENDING
    ).first()


def take_role(member, role):
    """A member takes a self-service role on."""
    _require_active(member)
    if not is_self_service_role(role):
        raise PermissionDenied("Members cannot take this role on themselves.")
    _require_qualified(member, role)
    return assign_role(member, role, actor=member, source=RoleAssignment.SOURCE_SELF)


def give_up_role(member, role):
    """A member gives up a self-service role."""
    _require_active(member)
    if not is_self_service_role(role):
        raise PermissionDenied("Ask this role's managers to take you off it.")
    return remove_role(member, role, actor=member, source=RoleAssignment.SOURCE_SELF)


def request_role_change(member, role, action, note=""):
    """Ask a request-policy role's managers to add or remove the member."""
    _require_active(member)
    if not role.is_active or role.join_policy != Role.JOIN_REQUEST:
        raise PermissionDenied("This role does not take requests.")
    if action not in (RoleRequest.ACTION_TAKE, RoleRequest.ACTION_GIVE_UP):
        raise ValidationError("Unknown request.")
    holds = _holds(member, role)
    if action == RoleRequest.ACTION_TAKE:
        if holds:
            raise ValidationError(f"You already hold {role.name}.")
        _require_qualified(member, role)
    elif not holds:
        raise ValidationError(f"You do not hold {role.name}.")
    if pending_request(member, role):
        raise ValidationError("You already have a request waiting for this role.")
    note = (note or "").strip()[:1000]
    with transaction.atomic():
        role_request = RoleRequest.objects.create(
            member=member, role=role, action=action, note=note
        )
        _record(
            RoleAssignmentEvent,
            member=member,
            role=role,
            action=RoleAssignmentEvent.ACTION_REQUESTED,
            actor=member,
            source=RoleAssignment.SOURCE_REQUEST,
            note=f"{role_request.get_action_display()}. {note}".strip(),
        )
    _notify_managers(role_request)
    return role_request


def role_manager_recipients(role):
    recipients = set(role.managers.filter(is_active=True))
    if role.manager_group_id:
        recipients.update(
            Member.objects.filter(groups=role.manager_group_id, is_active=True)
        )
    if not recipients:
        # Nobody named: tell the people who manage every role.
        from django.db.models import Q

        from members.group_policy import ROLE_MANAGER_PERMISSION

        app_label, codename = ROLE_MANAGER_PERMISSION.split(".", 1)
        perm_q = Q(
            groups__permissions__codename=codename,
            groups__permissions__content_type__app_label=app_label,
        ) | Q(
            user_permissions__codename=codename,
            user_permissions__content_type__app_label=app_label,
        )
        recipients.update(
            Member.objects.filter(is_active=True).filter(Q(is_superuser=True) | perm_q)
        )
    return recipients


def _notify_managers(role_request):
    from django.urls import reverse

    from notifications.models import Notification

    recipients = role_manager_recipients(role_request.role)
    recipients.discard(role_request.member)
    url = reverse("members:role_requests")
    verb = "hold" if role_request.action == RoleRequest.ACTION_TAKE else "give up"
    message = (
        f"{role_request.member.full_display_name} asked to {verb} the "
        f"{role_request.role.name} role."
    )
    for recipient in recipients:
        Notification.objects.create(user=recipient, message=message, url=url)


def _notify_member(role_request):
    from django.urls import reverse

    from notifications.models import Notification

    outcome = (
        "approved" if role_request.status == RoleRequest.STATUS_APPROVED else "declined"
    )
    verb = "hold" if role_request.action == RoleRequest.ACTION_TAKE else "give up"
    message = (
        f"Your request to {verb} the {role_request.role.name} role was " f"{outcome}."
    )
    if role_request.decision_note:
        message += f" {role_request.decision_note}"
    Notification.objects.create(
        user=role_request.member,
        message=message[:1000],
        url=reverse("members:member_view", args=[role_request.member_id]),
    )


def cancel_role_request(member, role_request):
    if role_request.member_id != member.pk:
        raise PermissionDenied("You can only cancel your own requests.")
    with transaction.atomic():
        locked = RoleRequest.objects.select_for_update().get(pk=role_request.pk)
        if locked.status != RoleRequest.STATUS_PENDING:
            raise ValidationError("This request has already been decided.")
        locked.status = RoleRequest.STATUS_CANCELLED
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_at"])
        _record(
            RoleAssignmentEvent,
            member=member,
            role=locked.role,
            action=RoleAssignmentEvent.ACTION_REQUEST_CANCELLED,
            actor=member,
            source=RoleAssignment.SOURCE_REQUEST,
        )
    return locked


def decide_role_request(actor, role_request, *, approve, note=""):
    """A role manager approves or declines a pending request."""
    role = role_request.role
    if not can_manage_role(actor, role):
        raise PermissionDenied("You do not manage this role.")
    note = (note or "").strip()[:1000]
    with transaction.atomic():
        locked = (
            RoleRequest.objects.select_for_update()
            .select_related("member", "role")
            .get(pk=role_request.pk)
        )
        if locked.status != RoleRequest.STATUS_PENDING:
            raise ValidationError("This request has already been decided.")
        if approve:
            if locked.action == RoleRequest.ACTION_TAKE:
                reason = missing_role_grant_authority(actor, role)
                if reason:
                    raise PermissionDenied(reason)
                _require_qualified(locked.member, role)
                assign_role(
                    locked.member,
                    role,
                    actor=actor,
                    source=RoleAssignment.SOURCE_REQUEST,
                    note=note,
                )
            else:
                remove_role(
                    locked.member,
                    role,
                    actor=actor,
                    source=RoleAssignment.SOURCE_REQUEST,
                    note=note,
                )
        else:
            _record(
                RoleAssignmentEvent,
                member=locked.member,
                role=role,
                action=RoleAssignmentEvent.ACTION_REQUEST_DECLINED,
                actor=actor,
                source=RoleAssignment.SOURCE_REQUEST,
                note=note,
            )
        locked.status = (
            RoleRequest.STATUS_APPROVED if approve else RoleRequest.STATUS_DECLINED
        )
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.decision_note = note
        locked.save(
            update_fields=["status", "decided_by", "decided_at", "decision_note"]
        )
    _notify_member(locked)
    return locked


def profile_role_rows(member):
    """Rows for the Roles section of a member's own profile page.

    Every role the member holds, plus every active role they could take on
    or ask for. Each row says what the member can do with it.
    """
    held_ids = set(
        RoleAssignment.objects.filter(member=member).values_list("role_id", flat=True)
    )
    roles = (
        Role.objects.filter(is_active=True)
        .prefetch_related("permissions")
        .order_by("sort_order", "name")
    )
    pending = {
        r.role_id: r
        for r in RoleRequest.objects.filter(
            member=member, status=RoleRequest.STATUS_PENDING
        )
    }
    from members.models import ClubQualificationType
    from members.roles import role_rating_requirements

    requirements = role_rating_requirements()
    required_ids = set().union(*requirements.values()) if requirements else set()
    types = {q.pk: q for q in ClubQualificationType.objects.filter(pk__in=required_ids)}
    rows = []
    for role in roles:
        held = role.pk in held_ids
        self_service = role.join_policy == Role.JOIN_OPEN and not role.permissions.all()
        by_request = role.join_policy == Role.JOIN_REQUEST
        if not held and not (self_service or by_request):
            continue
        missing = missing_ratings(member, role.key)
        missing_ids = {q.pk for q in missing}
        required = sorted(
            (
                {"qualification": types[pk], "met": pk not in missing_ids}
                for pk in requirements.get(role.key, ())
                if pk in types
            ),
            key=lambda item: item["qualification"].name,
        )
        if self_service:
            how = "Take it on yourself"
        elif by_request:
            how = "Members ask"
        else:
            how = "Managers assign"
        rows.append(
            {
                "role": role,
                "held": held,
                "eligible": held and not missing,
                "missing": missing,
                "missing_text": _missing_text(missing),
                "required": required,
                "how": how,
                "self_service": self_service,
                "by_request": by_request,
                "pending": pending.get(role.pk),
            }
        )
    return rows
