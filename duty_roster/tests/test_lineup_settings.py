"""Roster position line-up settings: scheduled, shown as a hole, required."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse

from duty_roster.models import DutyAssignment, DutyRoleDefinition, DutySwapRequest
from duty_roster.utils.email import notify_ops_status
from duty_roster.utils.positions import builtin_position, set_scheduled
from duty_roster.utils.role_resolution import RoleResolutionService
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Line-up Club",
        domain_name="lineup.example.org",
        club_abbreviation="LC",
    )


def _set(config, key, **fields):
    position = builtin_position(key, config)
    for name, value in fields.items():
        setattr(position, name, value)
    position.save()


@pytest.mark.django_db
def test_generator_schedules_only_scheduled_positions(config):
    set_scheduled(config, towpilot=True, duty_officer=True)
    DutyRoleDefinition.objects.create(
        site_configuration=config,
        key="wing_runner",
        display_name="Wing Runner",
        sort_order=200,
    )
    enabled = RoleResolutionService(site_configuration=config).get_enabled_roles()
    assert enabled == ["towpilot", "duty_officer", "wing_runner"]


@pytest.mark.django_db
def test_hole_follows_shown_as_hole(client, config):
    member = Member.objects.create_user(
        username="tug",
        password="pw",
        membership_status="Full Member",
        roles=["towpilot"],
    )
    assignment = DutyAssignment.objects.create(date=date.today() + timedelta(days=5))
    url = reverse(
        "duty_roster:volunteer_fill_role",
        kwargs={"assignment_id": assignment.pk, "role": "tow_pilot"},
    )
    client.force_login(member)

    assert client.post(url).status_code == 302
    assignment.refresh_from_db()
    assert assignment.member_id_for("towpilot") == member.pk

    assignment.assign("towpilot", None)
    assignment.save()
    _set(config, "towpilot", shown_as_hole=False)
    client.post(url)
    assignment.refresh_from_db()
    assert assignment.member_id_for("towpilot") is None


@pytest.mark.django_db
def test_shown_as_hole_is_for_built_in_positions_only(config):
    from django.core.exceptions import ValidationError

    position = DutyRoleDefinition(
        site_configuration=config, key="wing_runner", display_name="Wing Runner"
    )
    position.shown_as_hole = True
    with pytest.raises(ValidationError):
        position.full_clean()


@pytest.mark.django_db
@patch("duty_roster.utils.email.send_mail")
def test_adhoc_day_confirms_when_required_positions_are_filled(mock_send, config):
    instructor = Member.objects.create_user(
        username="cfi", membership_status="Full Member", roles=["instructor"]
    )
    tug = Member.objects.create_user(
        username="tug2", membership_status="Full Member", roles=["towpilot"]
    )
    # Default: tow pilot and duty officer are required.
    day = DutyAssignment.objects.create(
        date=date.today() + timedelta(days=3),
        is_scheduled=False,
        is_confirmed=False,
        crew={"towpilot": tug},
    )
    notify_ops_status(day)
    day.refresh_from_db()
    assert not day.is_confirmed

    # A club that needs only an instructor and a tow pilot.
    _set(config, "duty_officer", required_for_operations=False)
    _set(config, "instructor", required_for_operations=True)
    day.assign("instructor", instructor)
    day.save()
    notify_ops_status(day)
    day.refresh_from_db()
    assert day.is_confirmed


@pytest.mark.django_db
def test_swap_is_critical_when_its_position_is_required(config):
    requester = Member.objects.create_user(
        username="req", membership_status="Full Member"
    )
    day = date.today() + timedelta(days=9)
    tow = DutySwapRequest(requester=requester, original_date=day, role="TOW")
    ado = DutySwapRequest(requester=requester, original_date=day, role="ADO")
    assert tow.is_critical_role() and not ado.is_critical_role()

    _set(config, "assistant_duty_officer", required_for_operations=True)
    assert ado.is_critical_role()
