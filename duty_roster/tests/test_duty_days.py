"""Duty days setting and ad-hoc emails that name the required positions."""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.urls import reverse

from duty_roster.models import DutyAssignment
from duty_roster.roster_generator import get_duty_dates_in_range, get_duty_weekdays
from duty_roster.utils.email import notify_ops_status
from duty_roster.utils.positions import builtin_position, required_position_titles
from members.models import Member
from siteconfig.admin import SiteConfigurationAdminForm
from siteconfig.models import (
    MembershipStatus,
    SiteConfiguration,
    parse_duty_days,
    validate_duty_days,
)


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Duty Days Club",
        domain_name="dutydays.example.org",
        club_abbreviation="DD",
    )


def _set(config, key, **fields):
    position = builtin_position(key, config)
    for name, value in fields.items():
        setattr(position, name, value)
    position.save()


# A week in December 2026: Monday 7th to Sunday 13th.
WEEK_START = date(2026, 12, 7)
WEEK_END = date(2026, 12, 13)


def test_parse_duty_days():
    assert parse_duty_days("5,6") == (5, 6)
    assert parse_duty_days(" 6, 2 ,2 ") == (2, 6)
    assert parse_duty_days("") == ()
    with pytest.raises(ValueError):
        parse_duty_days("7")
    with pytest.raises(ValueError):
        parse_duty_days("sat")


def test_validate_duty_days_needs_at_least_one_day():
    validate_duty_days("3")
    with pytest.raises(ValidationError):
        validate_duty_days("")
    with pytest.raises(ValidationError):
        validate_duty_days("1,9")


@pytest.mark.django_db
def test_defaults_to_saturday_and_sunday_without_config():
    assert get_duty_weekdays() == (5, 6)
    assert get_duty_dates_in_range(WEEK_START, WEEK_END) == [
        date(2026, 12, 12),
        date(2026, 12, 13),
    ]


@pytest.mark.django_db
def test_new_config_keeps_weekends(config):
    assert config.duty_days == "5,6"
    assert get_duty_dates_in_range(WEEK_START, WEEK_END) == [
        date(2026, 12, 12),
        date(2026, 12, 13),
    ]


@pytest.mark.django_db
def test_generator_dates_follow_duty_days(config):
    config.duty_days = "2,5"  # Wednesday and Saturday
    config.save()
    assert get_duty_dates_in_range(WEEK_START, WEEK_END) == [
        date(2026, 12, 9),
        date(2026, 12, 12),
    ]


@pytest.mark.django_db
def test_admin_form_shows_and_saves_duty_days_as_checkboxes(config):
    form = SiteConfigurationAdminForm(instance=config)
    assert form.initial["duty_days"] == [5, 6]

    data = {
        name: value
        for name, value in form.initial.items()
        if value is not None and not isinstance(value, (list, dict))
    }
    data["duty_days"] = ["6", "2"]
    bound = SiteConfigurationAdminForm(data, instance=config)
    bound.is_valid()
    assert "duty_days" not in bound.errors
    assert bound.cleaned_data["duty_days"] == "2,6"

    data["duty_days"] = []
    bound = SiteConfigurationAdminForm(data, instance=config)
    bound.is_valid()
    assert "duty_days" in bound.errors


@pytest.mark.django_db
def test_blackout_calendar_offers_only_duty_days(client, config):
    config.duty_days = "2"  # Wednesdays only
    config.save()
    member = Member.objects.create_user(
        username="pilot", password="pw", membership_status="Full Member"
    )
    client.force_login(member)
    response = client.get(reverse("duty_roster:blackout_manage"))
    assert response.status_code == 200
    assert response.context["duty_weekdays"] == (2,)
    assert "Click on duty days (Wednesday)" in response.content.decode()
    offered = [
        day
        for month in response.context["months"]
        for week in month["calendar"]
        for day in week
        if day and f'value="{day.isoformat()}"' in response.content.decode()
    ]
    assert offered
    assert all(day.weekday() == 2 for day in offered)


@pytest.mark.django_db
def test_required_titles_use_club_titles_and_positions(config):
    assert required_position_titles(config) == ["Tow Pilot", "Duty Officer"]

    config.duty_officer_title = "Field Manager"
    config.save()
    _set(config, "instructor", required_for_operations=True)
    assert required_position_titles(config) == [
        "Instructor",
        "Tow Pilot",
        "Field Manager",
    ]


@pytest.mark.django_db
def test_adhoc_emails_name_the_required_positions(config, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    config.towpilot_title = "Tug Driver"
    config.save()
    _set(config, "duty_officer", required_for_operations=False)
    _set(config, "instructor", required_for_operations=True)

    day = DutyAssignment.objects.create(
        date=date.today() + timedelta(days=4), is_scheduled=False, is_confirmed=False
    )
    notify_ops_status(day)
    assert len(mail.outbox) == 1
    proposed = mail.outbox[0]
    assert "Instructor: At least one must confirm" in proposed.body
    assert "Tug Driver: At least one must confirm" in proposed.body
    assert "Duty Officer" not in proposed.body
    html = proposed.alternatives[0][0]
    assert "<strong>Tug Driver:</strong>" in html

    day.assign(
        "instructor",
        Member.objects.create_user(
            username="cfi", membership_status="Full Member", roles=["instructor"]
        ),
    )
    day.assign(
        "towpilot",
        Member.objects.create_user(
            username="tug", membership_status="Full Member", roles=["towpilot"]
        ),
    )
    day.save()
    notify_ops_status(day)
    assert len(mail.outbox) == 2
    confirmed = mail.outbox[1]
    assert "✓ Instructor: Confirmed" in confirmed.body
    assert "✓ Tug Driver: Confirmed" in confirmed.body
    assert "Duty Officer" not in confirmed.body


@pytest.mark.django_db
def test_proposed_email_when_no_position_is_required(config, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    _set(config, "towpilot", required_for_operations=False)
    _set(config, "duty_officer", required_for_operations=False)

    day = DutyAssignment.objects.create(
        date=date.today() + timedelta(days=4), is_scheduled=False, is_confirmed=False
    )
    notify_ops_status(day)
    assert len(mail.outbox) == 1
    body = mail.outbox[0].body
    assert "CREW NEEDED" not in body
    assert "please sign up on the duty roster" in body
