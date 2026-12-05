"""The calendar, ad-hoc sign-ups and surge read and write the crew's role rows.

Several tests put a member only in a role row, with the old column empty, to
show the pages no longer depend on the fixed columns.
"""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse

from duty_roster.models import DutyAssignment, DutyAssignmentRole
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Rows Club",
        domain_name="rows.example.org",
        club_abbreviation="RC",
    )


def _member(username, roles=()):
    return Member.objects.create_user(
        username=username,
        password="pw",
        first_name=username.title(),
        last_name="Flyer",
        email=f"{username}@example.org",
        membership_status="Full Member",
        roles=list(roles),
    )


def _row_only(assignment, key, member):
    """Put ``member`` in position ``key`` without touching the old column."""
    DutyAssignmentRole.objects.create(
        assignment=assignment, role_key=key, member=member
    )


def _day_kwargs(day):
    return {"year": day.year, "month": day.month, "day": day.day}


@pytest.mark.django_db
def test_day_view_shows_crew_from_rows(client, config):
    viewer = _member("viewer")
    tug = _member("tug", roles=["towpilot"])
    day = date.today() + timedelta(days=6)
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=True)
    _row_only(assignment, "towpilot", tug)
    assert assignment.tow_pilot_id is None

    client.force_login(viewer)
    response = client.get(
        reverse("duty_roster:calendar_day_detail", kwargs=_day_kwargs(day))
    )
    assert response.status_code == 200
    assert "Tug Flyer" in response.content.decode()


@pytest.mark.django_db
def test_month_calendar_shows_crew_from_rows(client, config):
    viewer = _member("viewer")
    do = _member("officer", roles=["duty_officer"])
    day = date.today() + timedelta(days=6)
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=True)
    _row_only(assignment, "duty_officer", do)

    client.force_login(viewer)
    response = client.get(
        reverse(
            "duty_roster:duty_calendar_month",
            kwargs={"year": day.year, "month": day.month},
        )
    )
    assert response.status_code == 200
    assert "Officer Flyer" in response.content.decode()


@pytest.mark.django_db
@patch("duty_roster.views.notify_ops_status")
def test_signup_fills_position_once(mock_notify, client, config):
    day = date.today() + timedelta(days=4)
    assignment = DutyAssignment.objects.create(
        date=day, is_scheduled=False, is_confirmed=False
    )
    first = _member("first", roles=["duty_officer"])
    second = _member("second", roles=["duty_officer"])

    url = reverse("duty_roster:calendar_dutyofficer_signup", kwargs=_day_kwargs(day))
    client.force_login(first)
    client.post(url)
    client.force_login(second)
    client.post(url)

    assignment = DutyAssignment.objects.get(pk=assignment.pk)
    assert assignment.member_for("duty_officer") == first
    assert assignment.duty_officer_id == first.pk
    assert mock_notify.call_count == 1


@pytest.mark.django_db
@patch("duty_roster.views.notify_ops_status")
def test_tow_signup_refused_for_the_days_instructor(mock_notify, client, config):
    day = date.today() + timedelta(days=4)
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=False)
    both = _member("both", roles=["towpilot", "instructor"])
    _row_only(assignment, "instructor", both)

    client.force_login(both)
    response = client.post(
        reverse("duty_roster:calendar_tow_signup", kwargs=_day_kwargs(day))
    )
    assert response.status_code == 403
    assert DutyAssignment.objects.get(pk=assignment.pk).member_for("towpilot") is None


@pytest.mark.django_db
@patch("duty_roster.views.notify_ops_status")
def test_rescind_unconfirms_using_required_positions(mock_notify, client, config):
    day = date.today() + timedelta(days=4)
    tug = _member("tug", roles=["towpilot"])
    do = _member("officer", roles=["duty_officer"])
    assignment = DutyAssignment.objects.create(
        date=day, is_scheduled=False, is_confirmed=True
    )
    assignment.assign("towpilot", tug)
    assignment.assign("duty_officer", do)

    client.force_login(tug)
    client.post(reverse("duty_roster:calendar_tow_rescind", kwargs=_day_kwargs(day)))

    assignment = DutyAssignment.objects.get(pk=assignment.pk)
    assert assignment.member_for("towpilot") is None
    assert assignment.tow_pilot_id is None
    assert assignment.member_for("duty_officer") == do
    assert not assignment.is_confirmed


@pytest.mark.django_db
@patch("duty_roster.views.notify_ops_status")
def test_rescind_by_someone_else_is_refused(mock_notify, client, config):
    day = date.today() + timedelta(days=4)
    tug = _member("tug", roles=["towpilot"])
    other = _member("other", roles=["towpilot"])
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=False)
    _row_only(assignment, "towpilot", tug)

    client.force_login(other)
    response = client.post(
        reverse("duty_roster:calendar_tow_rescind", kwargs=_day_kwargs(day))
    )
    assert response.status_code == 403
    assert DutyAssignment.objects.get(pk=assignment.pk).member_for("towpilot") == tug


@pytest.mark.django_db
@patch("duty_roster.views._notify_primary_instructor_surge_filled", return_value=True)
@patch("duty_roster.views._notify_instructors_surge_filled")
@patch(
    "duty_roster.views._notify_primary_instructor_surge_withdrawn", return_value=True
)
def test_surge_instructor_volunteer_and_retract(
    _withdrawn, _filled_all, _filled_primary, client, config
):
    day = date.today() + timedelta(days=4)
    primary = _member("primary", roles=["instructor"])
    surge = _member("surge", roles=["instructor"])
    assignment = DutyAssignment.objects.create(date=day, is_scheduled=True)
    _row_only(assignment, "instructor", primary)

    client.force_login(surge)
    client.post(
        reverse(
            "duty_roster:volunteer_surge_instructor",
            kwargs={"assignment_id": assignment.pk},
        )
    )
    assignment = DutyAssignment.objects.get(pk=assignment.pk)
    assert assignment.member_for("surge_instructor") == surge
    assert assignment.surge_instructor_id == surge.pk

    client.post(
        reverse(
            "duty_roster:retract_surge_instructor",
            kwargs={"assignment_id": assignment.pk},
        )
    )
    assignment = DutyAssignment.objects.get(pk=assignment.pk)
    assert assignment.member_for("surge_instructor") is None
    assert assignment.surge_instructor_id is None


@pytest.mark.django_db
def test_volunteer_opportunities_read_rows(config):
    from duty_roster.views_swap import _build_volunteer_opportunities

    tug = _member("tug", roles=["towpilot"])
    other = _member("other", roles=["towpilot"])
    filled_day = date.today() + timedelta(days=3)
    empty_day = date.today() + timedelta(days=4)
    filled = DutyAssignment.objects.create(date=filled_day, is_scheduled=True)
    DutyAssignment.objects.create(date=empty_day, is_scheduled=True)
    _row_only(filled, "towpilot", tug)

    tow_days = {
        o["date"]
        for o in _build_volunteer_opportunities(other, date.today())
        if o["kind"] == "hole" and "/tow_pilot/" in o["volunteer_url"]
    }
    assert empty_day in tow_days
    assert filled_day not in tow_days


@pytest.mark.django_db
def test_day_detail_is_a_full_page_unless_opened_in_the_popup(client, config):
    viewer = _member("viewer")
    day = date.today() + timedelta(days=6)
    DutyAssignment.objects.create(date=day, is_scheduled=True)
    url = reverse("duty_roster:calendar_day_detail", kwargs=_day_kwargs(day))
    client.force_login(viewer)

    # Opened directly (e.g. after volunteering): inside the site layout.
    page = client.get(url)
    assert "duty_roster/calendar_day_page.html" in [t.name for t in page.templates]
    assert "<nav" in page.content.decode()
    assert "Back to" in page.content.decode()

    # Loaded into the calendar popup by HTMX: just the fragment.
    fragment = client.get(url, HTTP_HX_REQUEST="true")
    names = [t.name for t in fragment.templates]
    assert "duty_roster/calendar_day_modal.html" in names
    assert "duty_roster/calendar_day_page.html" not in names
    assert "<nav" not in fragment.content.decode()
