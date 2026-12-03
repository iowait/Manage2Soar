"""Member-facing role actions: take on, give up, ask, and decide requests."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from members.decorators import non_kiosk_member_required
from members.models import Role, RoleRequest
from members.services import role_requests


def _error_text(exc):
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    return str(exc) or "That change is not allowed."


def _back_to_profile(request):
    return redirect("members:member_view", member_id=request.user.pk)


@require_POST
@non_kiosk_member_required
def role_take(request, role_id):
    role = get_object_or_404(Role, pk=role_id, is_active=True)
    try:
        role_requests.take_role(request.user, role)
        messages.success(request, f"You now hold the {role.name} role.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back_to_profile(request)


@require_POST
@non_kiosk_member_required
def role_give_up(request, role_id):
    role = get_object_or_404(Role, pk=role_id)
    try:
        role_requests.give_up_role(request.user, role)
        messages.success(request, f"You gave up the {role.name} role.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back_to_profile(request)


@require_POST
@non_kiosk_member_required
def role_request(request, role_id):
    role = get_object_or_404(Role, pk=role_id, is_active=True)
    try:
        role_requests.request_role_change(
            request.user,
            role,
            request.POST.get("action", RoleRequest.ACTION_TAKE),
            request.POST.get("note", ""),
        )
        messages.success(request, "Your request was sent to the role's managers.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back_to_profile(request)


@require_POST
@non_kiosk_member_required
def role_request_cancel(request, request_id):
    role_request_obj = get_object_or_404(
        RoleRequest, pk=request_id, member=request.user
    )
    try:
        role_requests.cancel_role_request(request.user, role_request_obj)
        messages.success(request, "Your request was cancelled.")
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return _back_to_profile(request)


@non_kiosk_member_required
def role_request_list(request):
    """Pending role requests the viewer may decide."""
    pending = (
        RoleRequest.objects.filter(status=RoleRequest.STATUS_PENDING)
        .select_related("member", "role")
        .order_by("created_at", "pk")
    )
    rows = []
    for item in pending:
        if not role_requests.can_manage_role(request.user, item.role):
            continue
        missing = []
        if item.action == RoleRequest.ACTION_TAKE:
            from members.roles import missing_ratings

            missing = missing_ratings(item.member, item.role.key)
        rows.append(
            {
                "request": item,
                "missing": missing,
                "authority_problem": (
                    role_requests.missing_role_grant_authority(request.user, item.role)
                    if item.action == RoleRequest.ACTION_TAKE
                    else ""
                ),
            }
        )
    manages_any = bool(rows) or any(
        role_requests.can_manage_role(request.user, role)
        for role in Role.objects.filter(is_active=True)
    )
    if not manages_any:
        raise PermissionDenied("You do not manage any roles.")
    return render(request, "members/roles/role_requests.html", {"rows": rows})


@require_POST
@non_kiosk_member_required
def role_request_decide(request, request_id):
    role_request_obj = get_object_or_404(
        RoleRequest.objects.select_related("role", "member"), pk=request_id
    )
    approve = request.POST.get("decision") == "approve"
    try:
        role_requests.decide_role_request(
            request.user,
            role_request_obj,
            approve=approve,
            note=request.POST.get("note", ""),
        )
        messages.success(
            request,
            f"Request from {role_request_obj.member.full_display_name} "
            f"{'approved' if approve else 'declined'}.",
        )
    except (PermissionDenied, ValidationError) as exc:
        messages.error(request, _error_text(exc))
    return redirect("members:role_requests")
