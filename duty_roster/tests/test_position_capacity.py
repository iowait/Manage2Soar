"""Roster positions with more than one place (capacity)."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse

from duty_roster.forms import DutyAssignmentForm
from duty_roster.models import DutyAssignment, DutySwapOffer, DutySwapRequest
from duty_roster.utils.positions import (
    builtin_position,
    has_open_place,
    minimum_crew_present,
    ordered_crew,
    position_capacity,
)
from duty_roster.views_swap import update_duty_assignments
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    config = SiteConfiguration.objects.create(
        club_name="Capacity Club",
        domain_name="capacity.example.org",
        club_abbreviation="CAP",
    )
    tow = builtin_position("towpilot", config)
    tow.capacity = 2
    tow.save()
    return config


def _member(username, roles=("towpilot",)):
    return Member.objects.create_user(
        username=username,
        password="pw",
        first_name=username.title(),
        last_name="Flyer",
        email=f"{username}@example.org",
        membership_status="Full Member",
        roles=list(roles),
    )


def _day(days=5, **kwargs):
    return DutyAssignment.objects.create(
        date=date.today() + timedelta(days=days), **kwargs
    )


@pytest.mark.django_db
def test_new_positions_have_one_place(config):
    assert builtin_position("duty_officer", config).capacity == 1
    assert position_capacity("duty_officer", config) == 1
    assert position_capacity("towpilot", config) == 2


@pytest.mark.django_db
def test_claim_fills_up_to_capacity(config):
    first, second, third = _member("first"), _member("second"), _member("third")
    day = _day()
    assert day.claim("towpilot", first, capacity=2)
    assert not day.claim("towpilot", first, capacity=2)  # no second place each
    assert day.claim("towpilot", second, capacity=2)
    assert not day.claim("towpilot", third, capacity=2)
    day = DutyAssignment.objects.get(pk=day.pk)
    assert day.members_for("towpilot") == [first, second]
    assert day.member_for("towpilot") == first
    assert day.filled_count("towpilot") == 2


@pytest.mark.django_db
def test_hole_stays_open_until_full(client, config):
    tug_a, tug_b, tug_c = _member("tuga"), _member("tugb"), _member("tugc")
    day = _day(crew={"towpilot": tug_a})
    assert has_open_place(day, "towpilot", config)

    url = reverse(
        "duty_roster:volunteer_fill_role",
        kwargs={"assignment_id": day.pk, "role": "tow_pilot"},
    )
    client.force_login(tug_b)
    client.post(url)
    day = DutyAssignment.objects.get(pk=day.pk)
    assert day.members_for("towpilot") == [tug_a, tug_b]
    assert not has_open_place(day, "towpilot", config)

    client.force_login(tug_c)
    client.post(url)
    assert DutyAssignment.objects.get(pk=day.pk).members_for("towpilot") == [
        tug_a,
        tug_b,
    ]


@pytest.mark.django_db
def test_required_position_counts_as_filled_with_one_member(config):
    day = _day(crew={"towpilot": _member("tug")})
    day.assign("duty_officer", _member("officer", roles=["duty_officer"]))
    assert minimum_crew_present(day, config)


@pytest.mark.django_db
@patch("duty_roster.views.notify_ops_status")
def test_rescind_removes_only_that_member(mock_notify, client, config):
    tug_a, tug_b = _member("tuga"), _member("tugb")
    day = _day(is_scheduled=False, crew={"towpilot": tug_a})
    day.claim("towpilot", tug_b, capacity=2)

    client.force_login(tug_b)
    client.post(
        reverse(
            "duty_roster:calendar_tow_rescind",
            kwargs={
                "year": day.date.year,
                "month": day.date.month,
                "day": day.date.day,
            },
        )
    )
    assert DutyAssignment.objects.get(pk=day.pk).members_for("towpilot") == [tug_a]


@pytest.mark.django_db
def test_swap_replaces_only_the_requester(config):
    tug_a, tug_b, offerer = _member("tuga"), _member("tugb"), _member("offerer")
    day = _day(days=10, crew={"towpilot": tug_a})
    day.claim("towpilot", tug_b, capacity=2)
    swap_request = DutySwapRequest.objects.create(
        requester=tug_b, original_date=day.date, role="TOW"
    )
    offer = DutySwapOffer.objects.create(
        swap_request=swap_request,
        offered_by=offerer,
        offer_type="cover",
        status="accepted",
    )
    update_duty_assignments(swap_request, offer)
    assert set(DutyAssignment.objects.get(pk=day.pk).members_for("towpilot")) == {
        tug_a,
        offerer,
    }


@pytest.mark.django_db
def test_roster_editor_keeps_other_members(config):
    tug_a, tug_b, tug_new = _member("tuga"), _member("tugb"), _member("tugnew")
    day = _day(crew={"towpilot": tug_a})
    day.claim("towpilot", tug_b, capacity=2)

    form = DutyAssignmentForm({"tow_pilot": tug_new.pk}, instance=day)
    assert form.is_valid(), form.errors
    form.save()
    assert set(DutyAssignment.objects.get(pk=day.pk).members_for("towpilot")) == {
        tug_new,
        tug_b,
    }


@pytest.mark.django_db
def test_every_member_is_listed(client, config):
    tug_a, tug_b = _member("tuga"), _member("tugb")
    day = _day(crew={"towpilot": tug_a})
    day.claim("towpilot", tug_b, capacity=2)

    assert [m for _k, _t, m in ordered_crew(day)] == [tug_a, tug_b]

    client.force_login(_member("viewer", roles=()))
    page = client.get(
        reverse(
            "duty_roster:calendar_day_detail",
            kwargs={
                "year": day.date.year,
                "month": day.date.month,
                "day": day.date.day,
            },
        ),
        HTTP_HX_REQUEST="true",
    ).content.decode()
    assert "Tuga Flyer" in page
    assert "Tugb Flyer" in page
