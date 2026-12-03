"""Members adding, editing and removing their own qualifications.

Only when Site Configuration → Member Profile Self-Service allows
"Qualifications". Entries count straight away, including for role
eligibility. Qualifications the app keeps up to date (system ones, from the
glider rating) stay read-only.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from members.decorators import non_kiosk_member_required
from members.forms import MyQualificationForm
from members.models import MemberQualification
from siteconfig.models import get_member_profile_field_policy


def can_self_edit_qualifications(site_config=None):
    return get_member_profile_field_policy("qualifications", site_config) == "direct"


def _require_policy():
    if not can_self_edit_qualifications():
        raise Http404("Members cannot edit their own qualifications here.")


def _own_entry(request, pk):
    entry = get_object_or_404(
        MemberQualification.objects.select_related("qualification"),
        pk=pk,
        member=request.user,
    )
    if entry.qualification.is_system_managed:
        raise Http404("This qualification is kept up to date by the app.")
    return entry


def _back(request):
    return redirect("members:member_view", member_id=request.user.pk)


def _save(request, form, success):
    try:
        form.save()
    except ValidationError as exc:
        form.add_error(None, exc)
        return None
    request.user.clear_role_cache()
    messages.success(request, success)
    return _back(request)


@non_kiosk_member_required
def my_qualification_add(request):
    _require_policy()
    form = MyQualificationForm(request.POST or None, member=request.user)
    if request.method == "POST" and form.is_valid():
        response = _save(request, form, "Qualification added.")
        if response:
            return response
    return render(
        request,
        "members/my_qualification_form.html",
        {"form": form, "entry": None},
    )


@non_kiosk_member_required
def my_qualification_edit(request, pk):
    _require_policy()
    entry = _own_entry(request, pk)
    form = MyQualificationForm(
        request.POST or None, instance=entry, member=request.user
    )
    if request.method == "POST" and form.is_valid():
        response = _save(request, form, "Qualification updated.")
        if response:
            return response
    return render(
        request,
        "members/my_qualification_form.html",
        {"form": form, "entry": entry},
    )


@require_POST
@non_kiosk_member_required
def my_qualification_delete(request, pk):
    _require_policy()
    entry = _own_entry(request, pk)
    name = entry.qualification.name
    entry.delete()
    request.user.clear_role_cache()
    messages.success(request, f"{name} removed from your qualifications.")
    return _back(request)
