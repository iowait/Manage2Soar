"""Member-facing group pages: browse, join, leave, request, and manage."""

from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from members.decorators import active_member_required, non_kiosk_member_required
from members.group_policy import (
    can_manage_group_members,
    can_manage_group_settings,
    group_settings,
    missing_grant_authority,
)
from members.models import GroupJoinRequest, Member, RoleMetadata
from members.services import group_membership
from members.utils.membership import get_active_membership_statuses


def _error_text(exc):
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    return str(exc) or "That change is not allowed."


def _back(group):
    return redirect("members:group_detail", group_id=group.pk)


def _sort_key(group):
    settings = group_settings(group)
    if settings is None:
        return (2, 0, group.name.lower())
    kind_rank = 0 if settings.kind == RoleMetadata.KIND_OFFICE else 1
    return (kind_rank, settings.sort_order, settings.display_name.lower())


@active_member_required
def group_list(request):
    """Every group, with its members visible to all active members."""
    groups = list(
        Group.objects.select_related("role_metadata").annotate(
            member_count=Count("user", filter=Q(user__is_active=True), distinct=True)
        )
    )
    groups.sort(key=_sort_key)
    my_group_ids = set(request.user.groups.values_list("pk", flat=True))
    pending = dict(
        GroupJoinRequest.objects.filter(
            member=request.user, status=GroupJoinRequest.STATUS_PENDING
        ).values_list("group_id", "action")
    )
    rows = []
    for group in groups:
        settings = group_settings(group)
        rows.append(
            {
                "group": group,
                "settings": settings,
                "name": settings.display_name if settings else group.name,
                "is_member": group.pk in my_group_ids,
                "pending_action": pending.get(group.pk),
                "join_policy": (
                    settings.join_policy if settings else RoleMetadata.JOIN_ADMIN
                ),
            }
        )
    return render(
        request,
        "members/groups/group_list.html",
        {"rows": rows, "can_manage_settings": can_manage_group_settings(request.user)},
    )


@active_member_required
def group_detail(request, group_id):
    group = get_object_or_404(
        Group.objects.select_related("role_metadata"), pk=group_id
    )
    settings = group_settings(group)
    members = (
        group.user_set.filter(is_active=True)
        .order_by("last_name", "first_name")
        .prefetch_related(
            Prefetch("role_assignments", to_attr="assignments_for_page"),
        )
    )
    member_rows = []
    for member in members:
        reasons = sorted(
            {
                (
                    "status"
                    if row.source == "status"
                    else {
                        "self": "joined",
                        "request": "approved request",
                    }.get(row.source_key, "added")
                )
                for row in member.assignments_for_page
                if row.group_id == group.pk
            }
        )
        member_rows.append({"member": member, "reasons": reasons})

    is_manager = can_manage_group_members(request.user, group)
    my_pending = GroupJoinRequest.objects.filter(
        member=request.user, group=group, status=GroupJoinRequest.STATUS_PENDING
    ).first()
    context = {
        "group": group,
        "settings": settings,
        "name": settings.display_name if settings else group.name,
        "join_policy": settings.join_policy if settings else RoleMetadata.JOIN_ADMIN,
        "member_rows": member_rows,
        "is_member": request.user.groups.filter(pk=group.pk).exists(),
        "my_pending": my_pending,
        "is_manager": is_manager,
        "managers": (
            list(settings.managers.filter(is_active=True)) if settings else []
        ),
        "manager_group": settings.manager_group if settings else None,
        "mailing_list": _group_mailing_list(settings),
    }
    if is_manager:
        context["pending_requests"] = (
            GroupJoinRequest.objects.filter(
                group=group, status=GroupJoinRequest.STATUS_PENDING
            )
            .select_related("member")
            .order_by("created_at")
        )
        context["can_add"] = not missing_grant_authority(request.user, group)
        member_ids = {row["member"].pk for row in member_rows}
        context["addable_members"] = (
            Member.objects.filter(
                is_active=True,
                membership_status__in=get_active_membership_statuses(),
            )
            .exclude(pk__in=member_ids)
            .order_by("last_name", "first_name")
        )
    return render(request, "members/groups/group_detail.html", context)


def _group_mailing_list(settings):
    if settings is None or not settings.has_mailing_list:
        return None
    from siteconfig.models import MailingList

    return MailingList.objects.filter(
        managed_by=f"group:{settings.key}", is_active=True
    ).first()


@require_POST
@non_kiosk_member_required
def group_join(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    try:
        group_membership.join_group(request.user, group)
        messages.success(request, "You joined the group.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(group)


@require_POST
@non_kiosk_member_required
def group_leave(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    try:
        still_member = group_membership.leave_group(request.user, group)
        if still_member:
            messages.info(
                request,
                "Your membership status keeps you in this group.",
            )
        else:
            messages.success(request, "You left the group.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(group)


@require_POST
@non_kiosk_member_required
def group_request(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    try:
        group_membership.request_change(
            request.user,
            group,
            request.POST.get("action", GroupJoinRequest.ACTION_JOIN),
            request.POST.get("note", ""),
        )
        messages.success(request, "Your request was sent to the group's managers.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(group)


@require_POST
@non_kiosk_member_required
def group_request_cancel(request, group_id, request_id):
    join_request = get_object_or_404(GroupJoinRequest, pk=request_id, group_id=group_id)
    try:
        group_membership.cancel_request(request.user, join_request)
        messages.success(request, "Your request was cancelled.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(join_request.group)


@require_POST
@non_kiosk_member_required
def group_request_decide(request, group_id, request_id):
    join_request = get_object_or_404(
        GroupJoinRequest.objects.select_related("group", "member"),
        pk=request_id,
        group_id=group_id,
    )
    approve = request.POST.get("decision") == "approve"
    try:
        group_membership.decide_request(
            request.user,
            join_request,
            approve=approve,
            note=request.POST.get("note", ""),
        )
        messages.success(
            request,
            f"Request from {join_request.member.full_display_name} "
            f"{'approved' if approve else 'declined'}.",
        )
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(join_request.group)


@require_POST
@non_kiosk_member_required
def group_member_add(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    member = get_object_or_404(Member, pk=request.POST.get("member_id") or 0)
    try:
        group_membership.manager_add_member(request.user, group, member)
        messages.success(request, f"{member.full_display_name} was added.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(group)


@require_POST
@non_kiosk_member_required
def group_member_remove(request, group_id, member_id):
    group = get_object_or_404(Group, pk=group_id)
    member = get_object_or_404(Member, pk=member_id)
    try:
        still_member = group_membership.manager_remove_member(
            request.user, group, member
        )
        if still_member:
            messages.info(
                request,
                f"{member.full_display_name} stays in the group through their "
                "membership status.",
            )
        else:
            messages.success(request, f"{member.full_display_name} was removed.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back(group)
