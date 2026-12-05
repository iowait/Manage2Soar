"""Swaps, logsheet prefill and the generators read and write the crew rows.

Members are put only in role rows, with the old columns empty, to show these
paths no longer depend on the fixed columns.
"""

from datetime import date, timedelta

import pytest
from django.urls import reverse

from duty_roster.models import (
    DutyAssignment,
    DutyAssignmentRole,
    DutySwapOffer,
    DutySwapRequest,
)
from duty_roster.utils.positions import set_scheduled
from duty_roster.views_swap import update_duty_assignments
from logsheet.forms import CreateLogsheetForm
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Swap Club",
        domain_name="swap.example.org",
        club_abbreviation="SC",
    )


def _member(username, roles=()):
    return Member.objects.create_user(
        username=username,
        password="pw",
        first_name=username.title(),
        last_name="Member",
        email=f"{username}@example.org",
        membership_status="Full Member",
        roles=list(roles),
    )


def _row_only(assignment, key, member):
    DutyAssignmentRole.objects.create(
        assignment=assignment, role_key=key, member=member
    )


@pytest.mark.django_db
def test_swap_request_ownership_reads_rows(client, config):
    set_scheduled(config, towpilot=True)
    tug = _member("tug", roles=["towpilot"])
    other = _member("other", roles=["towpilot"])
    day = date.today() + timedelta(days=10)
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=True)
    _row_only(assignment, "towpilot", tug)
    url = reverse(
        "duty_roster:create_swap_request",
        kwargs={"year": day.year, "month": day.month, "day": day.day, "role": "TOW"},
    )

    client.force_login(other)
    response = client.get(url)
    assert response.status_code == 302  # refused: not this member's position

    client.force_login(tug)
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_swap_moves_both_members_in_the_rows(config):
    alice = _member("alice", roles=["duty_officer"])
    bob = _member("bob", roles=["duty_officer"])
    alice_day = date.today() + timedelta(days=10)
    bob_day = date.today() + timedelta(days=17)
    alice_assignment = DutyAssignment.objects.create(date=alice_day, is_scheduled=True)
    bob_assignment = DutyAssignment.objects.create(date=bob_day, is_scheduled=True)
    _row_only(alice_assignment, "duty_officer", alice)
    _row_only(bob_assignment, "duty_officer", bob)

    swap_request = DutySwapRequest.objects.create(
        requester=alice, original_date=alice_day, role="DO"
    )
    offer = DutySwapOffer.objects.create(
        swap_request=swap_request,
        offered_by=bob,
        offer_type="swap",
        proposed_swap_date=bob_day,
        status="accepted",
    )
    update_duty_assignments(swap_request, offer)

    alice_assignment = DutyAssignment.objects.get(pk=alice_assignment.pk)
    bob_assignment = DutyAssignment.objects.get(pk=bob_assignment.pk)
    assert alice_assignment.member_for("duty_officer") == bob
    assert bob_assignment.member_for("duty_officer") == alice
    assert alice_assignment.duty_officer_id == bob.pk
    assert bob_assignment.duty_officer_id == alice.pk


@pytest.mark.django_db
def test_logsheet_form_prefills_crew_from_rows(config):
    do, cfi, tug = _member("do"), _member("cfi"), _member("tug")
    day = date.today()
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=True)
    _row_only(assignment, "duty_officer", do)
    _row_only(assignment, "instructor", cfi)
    _row_only(assignment, "towpilot", tug)

    form = CreateLogsheetForm(duty_assignment_date=day)
    assert form.fields["duty_officer"].initial == do.pk
    assert form.fields["duty_instructor"].initial == cfi.pk
    assert form.fields["tow_pilot"].initial == tug.pk
    assert form.fields["surge_tow_pilot"].initial is None


@pytest.mark.django_db
def test_logsheet_api_returns_crew_from_rows(client, config):
    viewer, tug = _member("viewer"), _member("tug")
    day = date.today()
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=True)
    _row_only(assignment, "towpilot", tug)

    client.force_login(viewer)
    data = client.get(
        reverse("logsheet:api_duty_assignment"), {"date": day.isoformat()}
    ).json()
    assert data["tow_pilot"] == tug.pk
    assert data["duty_officer"] is None
    assert set(data) == {
        "duty_officer",
        "assistant_duty_officer",
        "duty_instructor",
        "surge_instructor",
        "tow_pilot",
        "surge_tow_pilot",
    }


@pytest.mark.django_db
def test_previous_day_crew_comes_from_rows(config):
    from duty_roster.roster_generator import get_previous_scheduled_assignment

    tug = _member("tug")
    earlier = DutyAssignment.objects.create(
        date=date.today() + timedelta(days=1), is_scheduled=True
    )
    _row_only(earlier, "towpilot", tug)
    _row_only(earlier, "wing_runner", tug)

    previous = get_previous_scheduled_assignment(date.today() + timedelta(days=8))
    assert previous.member_id_for("towpilot") == tug.pk
    assert previous.member_id_for("wing_runner") == tug.pk
    assert previous.member_id_for("duty_officer") is None
