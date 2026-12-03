"""Joining, leaving and managing group membership.

Every change goes through the provenance service, so each membership has a
recorded reason and every grant or removal writes an audit event:

- a member joining an open group: manual source, key ``self``;
- a manager approving a request: manual source, key ``request``;
- a manager adding someone directly: manual source, key ``manager``.

Removing a member deletes the manual and legacy reasons for the group.
Membership owned by a membership-status rule stays until the status changes.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import router, transaction
from django.utils import timezone

from members.group_policy import (
    can_manage_group_members,
    group_settings,
    missing_grant_authority,
)
from members.models import GroupJoinRequest, Member, MemberRoleAssignment, RoleMetadata
from members.role_audit import internal_group_write_scope
from members.services.role_assignments import (
    _set_manual_role_internal,
    delete_role_assignments,
)
from members.utils.membership import is_active_member


def is_group_member(member, group):
    return member.groups.filter(pk=group.pk).exists()


def _policy(group):
    settings = group_settings(group)
    return settings.join_policy if settings else RoleMetadata.JOIN_ADMIN


def _require_active(member):
    if not is_active_member(member):
        raise PermissionDenied("Only active members can join or leave groups.")


def _add(member, group, *, actor, source_key):
    _set_manual_role_internal(
        member, group, enabled=True, actor=actor, source_key=source_key
    )
    member.clear_office_cache()


def _remove(member, group, *, actor):
    """Remove every manual and legacy reason; return True if still a member."""
    using = member._state.db or router.db_for_write(Member, instance=member)
    with transaction.atomic(using=using):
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
    return still_owned


def join_group(member, group):
    """A member joins an open group themselves."""
    _require_active(member)
    if _policy(group) != RoleMetadata.JOIN_OPEN:
        raise PermissionDenied("This group does not allow members to join directly.")
    _add(member, group, actor=member, source_key="self")


def leave_group(member, group):
    """A member leaves an open group themselves."""
    _require_active(member)
    if _policy(group) != RoleMetadata.JOIN_OPEN:
        raise PermissionDenied("Ask this group's managers to remove you.")
    return _remove(member, group, actor=member)


def request_change(member, group, action, note=""):
    """Ask a request-policy group's managers to add or remove the member."""
    _require_active(member)
    if _policy(group) != RoleMetadata.JOIN_REQUEST:
        raise PermissionDenied("This group does not take requests.")
    if action not in (GroupJoinRequest.ACTION_JOIN, GroupJoinRequest.ACTION_LEAVE):
        raise ValidationError("Unknown request.")
    in_group = is_group_member(member, group)
    if action == GroupJoinRequest.ACTION_JOIN and in_group:
        raise ValidationError("You are already in this group.")
    if action == GroupJoinRequest.ACTION_LEAVE and not in_group:
        raise ValidationError("You are not in this group.")
    if GroupJoinRequest.objects.filter(
        member=member, group=group, status=GroupJoinRequest.STATUS_PENDING
    ).exists():
        raise ValidationError("You already have a request waiting for this group.")
    join_request = GroupJoinRequest.objects.create(
        member=member, group=group, action=action, note=(note or "").strip()[:1000]
    )
    _notify_managers(join_request)
    return join_request


def _notify_managers(join_request):
    """Tell the group's own managers that a request is waiting."""
    from django.urls import reverse

    from notifications.models import Notification

    settings = group_settings(join_request.group)
    if settings is None:
        return
    recipients = set(settings.managers.filter(is_active=True))
    if settings.manager_group_id:
        recipients.update(
            Member.objects.filter(groups=settings.manager_group_id, is_active=True)
        )
    recipients.discard(join_request.member)
    url = reverse("members:group_detail", args=[join_request.group_id])
    verb = "join" if join_request.action == GroupJoinRequest.ACTION_JOIN else "leave"
    message = (
        f"{join_request.member.full_display_name} asked to {verb} "
        f"{settings.display_name}."
    )
    for recipient in recipients:
        Notification.objects.create(user=recipient, message=message, url=url)


def cancel_request(member, join_request):
    if join_request.member_id != member.pk:
        raise PermissionDenied("You can only cancel your own requests.")
    if join_request.status != GroupJoinRequest.STATUS_PENDING:
        raise ValidationError("This request has already been decided.")
    join_request.status = GroupJoinRequest.STATUS_CANCELLED
    join_request.decided_at = timezone.now()
    join_request.save(update_fields=["status", "decided_at"])


def decide_request(actor, join_request, *, approve, note=""):
    """A manager approves or declines a pending request."""
    group = join_request.group
    if not can_manage_group_members(actor, group):
        raise PermissionDenied("You do not manage this group.")
    with transaction.atomic():
        locked = GroupJoinRequest.objects.select_for_update().get(pk=join_request.pk)
        if locked.status != GroupJoinRequest.STATUS_PENDING:
            raise ValidationError("This request has already been decided.")
        if approve:
            if locked.action == GroupJoinRequest.ACTION_JOIN:
                reason = missing_grant_authority(actor, group)
                if reason:
                    raise PermissionDenied(reason)
                _add(locked.member, group, actor=actor, source_key="request")
            else:
                _remove(locked.member, group, actor=actor)
        locked.status = (
            GroupJoinRequest.STATUS_APPROVED
            if approve
            else GroupJoinRequest.STATUS_DECLINED
        )
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.decision_note = (note or "").strip()[:1000]
        locked.save(
            update_fields=["status", "decided_by", "decided_at", "decision_note"]
        )
    return locked


def manager_add_member(actor, group, member):
    reason = missing_grant_authority(actor, group)
    if reason:
        raise PermissionDenied(reason)
    _add(member, group, actor=actor, source_key="manager")


def manager_remove_member(actor, group, member):
    if not can_manage_group_members(actor, group):
        raise PermissionDenied("You do not manage this group.")
    return _remove(member, group, actor=actor)
