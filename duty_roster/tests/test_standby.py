"""Standby: available if needed for a full position on a duty day."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.core import mail
from django.urls import reverse

from duty_roster.models import (
    DutyAssignment,
    DutyStandby,
    DutySwapRequest,
)
from duty_roster.utils.positions import builtin_position
from duty_roster.utils.standby import (
    can_stand_by,
    join_standby,
    standby_members,
    standby_offers,
)
from duty_roster.views_swap import send_swap_request_notifications
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration


@pytest.fixture
def config(db, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Standby Club",
        domain_name="standby.example.org",
        club_abbreviation="SB",
    )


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


def _full_tow_day(tug, days=6):
    return DutyAssignment.objects.create(
        date=date.today() + timedelta(days=days), crew={"towpilot": tug}
    )


def _day_url(day):
    return reverse(
        "duty_roster:calendar_day_detail",
        kwargs={"year": day.date.year, "month": day.date.month, "day": day.date.day},
    )


@pytest.mark.django_db
def test_standby_only_for_full_positions_you_can_fill(config):
    tug, spare, officer = _member("tug"), _member("spare"), _member("officer", ())
    day = _full_tow_day(tug)
    assert can_stand_by(day, "towpilot", spare)
    assert not can_stand_by(day, "towpilot", tug)  # already holds it
    assert not can_stand_by(day, "towpilot", officer)  # not a tow pilot
    assert not can_stand_by(day, "duty_officer", officer)  # not full

    position = builtin_position("towpilot", config)
    position.capacity = 2
    position.save()
    day = DutyAssignment.objects.get(pk=day.pk)
    assert not can_stand_by(day, "towpilot", spare)  # a place is free


@pytest.mark.django_db
def test_join_and_leave_from_the_day_view(client, config):
    tug, spare = _member("tug"), _member("spare")
    day = _full_tow_day(tug)
    client.force_login(spare)

    page = client.get(_day_url(day), HTTP_HX_REQUEST="true").content.decode()
    assert "Stand by for Tow Pilot" in page

    join = reverse(
        "duty_roster:standby_join",
        kwargs={"assignment_id": day.pk, "role": "tow_pilot"},
    )
    response = client.post(join)
    assert response.status_code == 302
    assert standby_members(day, "towpilot") == [spare]
    page = client.get(_day_url(day), HTTP_HX_REQUEST="true").content.decode()
    assert "You&#x27;re on standby" in page or "You're on standby" in page

    client.post(
        reverse(
            "duty_roster:standby_leave",
            kwargs={"assignment_id": day.pk, "role": "tow_pilot"},
        )
    )
    assert standby_members(day, "towpilot") == []


@pytest.mark.django_db
def test_join_refused_when_not_eligible(client, config):
    tug = _member("tug")
    day = _full_tow_day(tug)
    client.force_login(tug)
    client.post(
        reverse(
            "duty_roster:standby_join",
            kwargs={"assignment_id": day.pk, "role": "tow_pilot"},
        )
    )
    assert not DutyStandby.objects.exists()


@pytest.mark.django_db
def test_names_shown_to_duty_officer_only(config):
    tug, spare = _member("tug"), _member("spare")
    officer = _member("officer", ("duty_officer",))
    other = _member("other", ("towpilot",))
    day = _full_tow_day(tug)
    day.assign("duty_officer", officer)
    join_standby(day, "towpilot", spare)

    seen_by_do = standby_offers(day, officer, config, can_see_names=True)
    assert [o["members"] for o in seen_by_do] == [[spare]]
    seen_by_other = standby_offers(day, other, config)
    assert all(o["members"] == [] for o in seen_by_other)


@pytest.mark.django_db(transaction=True)
def test_standby_emailed_when_a_place_opens(config):
    tug, spare = _member("tug"), _member("spare")
    day = _full_tow_day(tug)
    join_standby(day, "towpilot", spare)

    day.unassign("towpilot", tug)

    assert [m.to for m in mail.outbox] == [["spare@example.org"]]
    assert "place opened" in mail.outbox[0].subject


@pytest.mark.django_db(transaction=True)
def test_no_email_when_the_day_is_deleted_or_swapped(config):
    tug, spare, cover = _member("tug"), _member("spare"), _member("cover")
    day = _full_tow_day(tug)
    join_standby(day, "towpilot", spare)

    day.replace("towpilot", tug, cover)  # place refilled, not opened
    assert mail.outbox == []

    day.delete()
    assert mail.outbox == []


@pytest.mark.django_db
def test_taking_a_place_ends_standby(config):
    tug, spare = _member("tug"), _member("spare")
    day = _full_tow_day(tug)
    join_standby(day, "towpilot", spare)
    day.unassign("towpilot", tug)
    assert day.claim("towpilot", spare)
    assert standby_members(day, "towpilot") == []


@pytest.mark.django_db
def test_swap_request_reaches_standby_first(config):
    tug, spare = _member("tug"), _member("spare")
    others = [_member(f"other{i}") for i in range(2)]
    day = _full_tow_day(tug, days=10)
    join_standby(day, "towpilot", spare)
    swap_request = DutySwapRequest.objects.create(
        requester=tug, original_date=day.date, role="TOW"
    )

    with patch("duty_roster.views_swap.send_mail") as send:
        send_swap_request_notifications(swap_request)

    recipients = [call.kwargs["recipient_list"][0] for call in send.call_args_list]
    assert recipients[0] == "spare@example.org"
    assert {o.email for o in others} <= set(recipients)
    assert "on standby for this day" in send.call_args_list[0].kwargs["html_message"]
    assert "on standby" not in send.call_args_list[1].kwargs["html_message"]


@pytest.mark.django_db
def test_second_member_sees_their_crew_actions(client, config):
    position = builtin_position("towpilot", config)
    position.capacity = 2
    position.save()
    tug, second = _member("tug"), _member("second")
    day = DutyAssignment.objects.create(
        date=date.today() + timedelta(days=6),
        is_scheduled=False,
        crew={"towpilot": tug},
    )
    day.claim("towpilot", second, capacity=2)

    client.force_login(second)
    page = client.get(_day_url(day), HTTP_HX_REQUEST="true").content.decode()
    assert "Your Crew Actions" in page
    assert "Rescind Tow Pilot Signup" in page or "calendar/tow-rescind" in page
