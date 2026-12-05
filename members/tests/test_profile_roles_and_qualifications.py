"""Roles and qualifications a member manages from their own profile page."""

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from members.models import (
    ClubQualificationType,
    Member,
    MemberQualification,
    Role,
    RoleAssignment,
    RoleAssignmentEvent,
    RoleRatingRequirement,
    RoleRequest,
)
from members.services import role_requests
from notifications.models import Notification
from siteconfig.models import SiteConfiguration, default_member_profile_field_policies


def make_member(username, **extra):
    return Member.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pw",
        membership_status="Full Member",
        **extra,
    )


@pytest.fixture
def member(db):
    return make_member("pilot")


@pytest.fixture
def manager(db):
    return make_member("manager")


@pytest.fixture
def safety(db):
    return ClubQualificationType.objects.create(code="SAFE", name="Safety briefing")


@pytest.fixture
def open_role(db):
    return Role.objects.create(
        key="wing_runner", name="Wing Runner", join_policy=Role.JOIN_OPEN
    )


@pytest.fixture
def request_role(db, manager):
    role = Role.objects.create(
        key="field_manager", name="Field Manager", join_policy=Role.JOIN_REQUEST
    )
    role.managers.add(manager)
    return role


def site_config(qualifications="disabled"):
    return SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="testclub.com",
        club_abbreviation="TC",
        member_profile_self_service_enabled=True,
        member_profile_field_policies=default_member_profile_field_policies(),
        member_profile_qualifications_direct=qualifications == "direct",
    )


# --- self-service roles ---------------------------------------------------


@pytest.mark.django_db
def test_member_takes_on_and_gives_up_open_role(member, open_role):
    role_requests.take_role(member, open_role)
    holding = RoleAssignment.objects.get(member=member, role=open_role)
    assert holding.source == RoleAssignment.SOURCE_SELF
    role_requests.give_up_role(member, open_role)
    assert not RoleAssignment.objects.filter(member=member, role=open_role).exists()
    actions = list(
        RoleAssignmentEvent.objects.filter(role=open_role).values_list(
            "action", flat=True
        )
    )
    assert actions == ["assigned", "removed"]


@pytest.mark.django_db
def test_take_on_needs_required_qualification(member, open_role, safety):
    RoleRatingRequirement.objects.create(role=open_role, rating=safety)
    with pytest.raises(ValidationError, match="Safety briefing"):
        role_requests.take_role(member, open_role)
    MemberQualification.objects.create(member=member, qualification=safety)
    role_requests.take_role(member, open_role)
    assert RoleAssignment.objects.filter(member=member, role=open_role).exists()


@pytest.mark.django_db
def test_role_with_permissions_is_never_self_service(member, open_role):
    open_role.permissions.add(
        Permission.objects.get(codename="can_manage_member_roles")
    )
    with pytest.raises(PermissionDenied):
        role_requests.take_role(member, open_role)


@pytest.mark.django_db
def test_admin_policy_role_cannot_be_taken_or_requested(member):
    role = Role.objects.create(key="secret", name="Secret")
    with pytest.raises(PermissionDenied):
        role_requests.take_role(member, role)
    with pytest.raises(PermissionDenied):
        role_requests.request_role_change(member, role, RoleRequest.ACTION_TAKE)


# --- requests -------------------------------------------------------------


@pytest.mark.django_db
def test_request_notifies_managers_and_approval_assigns(member, manager, request_role):
    req = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_TAKE, "happy to help"
    )
    assert Notification.objects.filter(user=manager).exists()
    with pytest.raises(ValidationError):
        role_requests.request_role_change(member, request_role, RoleRequest.ACTION_TAKE)
    role_requests.decide_role_request(manager, req, approve=True)
    holding = RoleAssignment.objects.get(member=member, role=request_role)
    assert holding.source == RoleAssignment.SOURCE_REQUEST
    assert Notification.objects.filter(user=member).exists()
    actions = list(
        RoleAssignmentEvent.objects.filter(role=request_role).values_list(
            "action", flat=True
        )
    )
    assert actions == ["requested", "assigned"]


@pytest.mark.django_db
def test_request_blocked_while_qualification_missing(member, request_role, safety):
    RoleRatingRequirement.objects.create(role=request_role, rating=safety)
    with pytest.raises(ValidationError, match="Safety briefing"):
        role_requests.request_role_change(member, request_role, RoleRequest.ACTION_TAKE)


@pytest.mark.django_db
def test_approval_never_skips_qualifications(member, manager, request_role, safety):
    req = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_TAKE
    )
    # A requirement added after the request was made still applies.
    RoleRatingRequirement.objects.create(role=request_role, rating=safety)
    from members.roles import clear_requirements_cache

    clear_requirements_cache()
    with pytest.raises(ValidationError):
        role_requests.decide_role_request(manager, req, approve=True)
    assert not RoleAssignment.objects.filter(member=member, role=request_role).exists()


@pytest.mark.django_db
def test_only_managers_decide(member, request_role):
    outsider = make_member("outsider")
    req = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_TAKE
    )
    with pytest.raises(PermissionDenied):
        role_requests.decide_role_request(outsider, req, approve=True)


@pytest.mark.django_db
def test_named_manager_cannot_hand_out_permissions_they_lack(
    member, manager, request_role
):
    request_role.permissions.add(
        Permission.objects.get(codename="can_manage_member_roles")
    )
    req = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_TAKE
    )
    with pytest.raises(PermissionDenied):
        role_requests.decide_role_request(manager, req, approve=True)


@pytest.mark.django_db
def test_manager_group_members_manage_role(member, request_role):
    group = Group.objects.create(name="Field crew leads")
    lead = make_member("lead")
    lead.groups.add(group)
    request_role.manager_group = group
    request_role.save()
    req = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_TAKE
    )
    role_requests.decide_role_request(lead, req, approve=False, note="Not yet")
    req.refresh_from_db()
    assert req.status == RoleRequest.STATUS_DECLINED
    assert RoleAssignmentEvent.objects.filter(
        role=request_role, action=RoleAssignmentEvent.ACTION_REQUEST_DECLINED
    ).exists()


@pytest.mark.django_db
def test_member_cancels_and_asks_to_give_up(member, manager, request_role):
    req = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_TAKE
    )
    role_requests.cancel_role_request(member, req)
    req.refresh_from_db()
    assert req.status == RoleRequest.STATUS_CANCELLED
    RoleAssignment.objects.create(member=member, role=request_role)
    give_up = role_requests.request_role_change(
        member, request_role, RoleRequest.ACTION_GIVE_UP
    )
    role_requests.decide_role_request(manager, give_up, approve=True)
    assert not RoleAssignment.objects.filter(member=member, role=request_role).exists()


# --- profile page ---------------------------------------------------------


@pytest.mark.django_db
def test_profile_shows_role_buttons_and_disables_unqualified_ask(
    client, member, open_role, request_role, safety
):
    site_config()
    RoleRatingRequirement.objects.create(role=request_role, rating=safety)
    client.force_login(member)
    response = client.get(reverse("members:member_view", args=[member.pk]))
    html = response.content.decode()
    assert "Join or leave roles" in html
    assert "Take on" in html
    assert "Ask to hold" in html
    # The role's tile names the missing qualification.
    assert "Safety briefing · missing" in html
    assert 'class="role-tile' in html
    assert 'disabled title="Needs Safety briefing"' in html
    assert "Members ask" in html and "Take it on yourself" in html
    # Closed until a request is waiting.
    assert '<details class="profile-roles mt-2" id="profile-roles">' in html


@pytest.mark.django_db
def test_profile_role_tiles_group_held_and_available_roles(
    client, member, open_role, request_role
):
    site_config()
    open_role.description = "Runs the wing on launch."
    open_role.save()
    role_requests.take_role(member, open_role)
    client.force_login(member)
    html = client.get(reverse("members:member_view", args=[member.pk])).content.decode()

    mine = html.index("Your roles")
    other = html.index("Roles you can take on")
    assert mine < html.index("Wing Runner", mine) < other
    assert html.index("Field Manager", other) > other
    assert "Runs the wing on launch." in html
    assert 'class="role-tile is-held"' in html
    assert "No qualifications needed" in html
    # Full card width, below the two-column details (not inside a half column).
    assert html.index("Membership Status") < html.index('id="profile-roles"')


@pytest.mark.django_db
def test_profile_roles_section_opens_when_a_request_is_waiting(
    client, member, request_role
):
    site_config()
    role_requests.request_role_change(member, request_role, RoleRequest.ACTION_TAKE)
    client.force_login(member)
    html = client.get(reverse("members:member_view", args=[member.pk])).content.decode()
    assert '<details class="profile-roles mt-2" id="profile-roles" open>' in html
    assert "1 request waiting" in html
    assert "Cancel request" in html
    assert 'class="role-tile is-pending"' in html
    assert "· waiting" in html


@pytest.mark.django_db
def test_profile_post_take_and_request(client, member, open_role, request_role):
    site_config()
    client.force_login(member)
    client.post(reverse("members:role_take", args=[open_role.pk]))
    assert RoleAssignment.objects.filter(member=member, role=open_role).exists()
    client.post(
        reverse("members:role_request", args=[request_role.pk]), {"action": "take"}
    )
    assert RoleRequest.objects.filter(
        member=member, role=request_role, status="pending"
    ).exists()


@pytest.mark.django_db
def test_role_requests_page_for_managers_only(client, member, manager, request_role):
    site_config()
    role_requests.request_role_change(member, request_role, RoleRequest.ACTION_TAKE)
    client.force_login(manager)
    response = client.get(reverse("members:role_requests"))
    assert response.status_code == 200
    assert "Field Manager" in response.content.decode()
    client.force_login(make_member("someone"))
    assert client.get(reverse("members:role_requests")).status_code == 403


# --- self-entered qualifications -------------------------------------------


@pytest.mark.django_db
def test_qualification_self_service_off_by_default(client, member, safety):
    site_config()
    client.force_login(member)
    assert client.get(reverse("members:my_qualification_add")).status_code == 404
    response = client.get(reverse("members:member_view", args=[member.pk]))
    assert "Add a qualification" not in response.content.decode()


@pytest.mark.django_db
def test_member_adds_edits_and_removes_own_qualification(
    client, member, safety, open_role
):
    site_config("direct")
    RoleRatingRequirement.objects.create(role=open_role, rating=safety)
    client.force_login(member)
    response = client.post(
        reverse("members:my_qualification_add"),
        {"qualification": safety.pk, "date_awarded": "2026-11-01", "notes": ""},
    )
    assert response.status_code == 302
    entry = MemberQualification.objects.get(member=member, qualification=safety)
    assert entry.instructor == member  # records who entered it
    # Counts straight away, including for role eligibility.
    role_requests.take_role(member, open_role)

    response = client.post(
        reverse("members:my_qualification_edit", args=[entry.pk]),
        {"date_awarded": "2026-11-02", "expiration_date": "2027-11-02"},
    )
    assert response.status_code == 302
    entry.refresh_from_db()
    assert str(entry.expiration_date) == "2027-11-02"

    client.post(reverse("members:my_qualification_delete", args=[entry.pk]))
    assert not MemberQualification.objects.filter(pk=entry.pk).exists()


@pytest.mark.django_db
def test_system_qualifications_stay_read_only(client, member):
    site_config("direct")
    # The app mirrors the member's glider rating into a system entry.
    entry = MemberQualification.objects.filter(
        member=member, qualification__is_system_managed=True
    ).first()
    if entry is None:
        system = ClubQualificationType.objects.create(
            code="SYS-X", name="System", is_system_managed=True
        )
        entry = MemberQualification(member=member, qualification=system)
        entry._system_write = True
        entry.save()
    system = entry.qualification
    client.force_login(member)
    assert (
        client.get(
            reverse("members:my_qualification_edit", args=[entry.pk])
        ).status_code
        == 404
    )
    assert (
        client.post(
            reverse("members:my_qualification_delete", args=[entry.pk])
        ).status_code
        == 404
    )
    response = client.post(
        reverse("members:my_qualification_add"), {"qualification": system.pk}
    )
    assert response.status_code == 200  # not offered, form error


@pytest.mark.django_db
def test_cannot_touch_someone_elses_qualification(client, member, safety):
    site_config("direct")
    other = make_member("other")
    entry = MemberQualification.objects.create(member=other, qualification=safety)
    client.force_login(member)
    assert (
        client.post(
            reverse("members:my_qualification_delete", args=[entry.pk])
        ).status_code
        == 404
    )


@pytest.mark.django_db
def test_self_award_rule_still_applies_outside_self_service(member, safety):
    with pytest.raises(ValidationError):
        MemberQualification.objects.create(
            member=member, qualification=safety, instructor=member
        )
