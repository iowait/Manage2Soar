"""A duty day's crew read from and written to its role rows."""

import importlib
from datetime import date, timedelta

import pytest
from django.apps import apps as django_apps
from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from duty_roster.models import DutyAssignment, DutyAssignmentRole, DutyRoleDefinition
from duty_roster.utils.positions import ordered_crew
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration

resync_migration = importlib.import_module(
    "duty_roster.migrations.0022_resync_assignment_role_rows"
)


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Crew Club",
        domain_name="crew.example.org",
        club_abbreviation="CC",
    )


def _member(username, roles=(), email=None):
    return Member.objects.create_user(
        username=username,
        password="pw",
        first_name=username.title(),
        last_name="Pilot",
        email=email or f"{username}@example.org",
        membership_status="Full Member",
        roles=list(roles),
    )


def _rows(assignment):
    return dict(
        DutyAssignmentRole.objects.filter(assignment=assignment).values_list(
            "role_key", "member__username"
        )
    )


@pytest.mark.django_db
def test_assign_writes_the_row_and_the_column(config):
    tug = _member("tug")
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=3))

    day.assign("towpilot", tug)
    assert _rows(day) == {"towpilot": "tug"}
    assert day.tow_pilot == tug
    day.refresh_from_db()
    assert day.tow_pilot_id == tug.pk
    assert day.member_for("towpilot") == tug
    assert day.crew() == {"towpilot": tug}
    assert day.holds(tug) and day.holds(tug, "towpilot")
    assert not day.holds(tug, "instructor")

    day.assign("towpilot", None)
    day.refresh_from_db()
    assert _rows(day) == {}
    assert day.tow_pilot_id is None
    assert day.member_for("towpilot") is None


@pytest.mark.django_db
def test_assign_a_club_position_has_no_column(config):
    runner = _member("runner")
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=3))
    day.assign("wing_runner", runner)
    assert day.member_for("wing_runner") == runner
    assert DutyAssignmentRole.objects.get(assignment=day).legacy_role_key == ""


@pytest.mark.django_db
def test_claim_succeeds_once(config):
    first, second = _member("first"), _member("second")
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=3))

    assert day.claim("duty_officer", first)
    assert not DutyAssignment.objects.get(pk=day.pk).claim("duty_officer", second)
    day.refresh_from_db()
    assert day.member_for("duty_officer") == first
    assert day.duty_officer_id == first.pk


@pytest.mark.django_db
def test_claim_refused_when_holding_an_exclusive_position(config):
    cfi = _member("cfi")
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=3))
    day.assign("instructor", cfi)
    assert not day.claim("towpilot", cfi, unless_holding=("instructor",))
    assert day.member_for("towpilot") is None
    assert not DutyAssignmentRole.objects.filter(
        assignment=day, role_key="towpilot"
    ).exists()


@pytest.mark.django_db
def test_crew_uses_prefetched_rows(config, django_assert_num_queries):
    tug = _member("tug")
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=3))
    day.assign("towpilot", tug)
    day = DutyAssignment.objects.prefetch_related("role_rows__member").get(pk=day.pk)
    with django_assert_num_queries(0):
        assert day.member_for("towpilot") == tug
        assert day.crew() == {"towpilot": tug}


@pytest.mark.django_db
def test_volunteering_creates_the_role_row(client, config):
    tug = _member("volunteer", roles=["towpilot"])
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=5))
    client.force_login(tug)
    url = reverse(
        "duty_roster:volunteer_fill_role",
        kwargs={"assignment_id": day.pk, "role": "tow_pilot"},
    )
    client.post(url)
    day.refresh_from_db()
    assert _rows(day) == {"towpilot": "volunteer"}
    assert day.tow_pilot_id == tug.pk

    # A second volunteer is told the position is taken.
    other = _member("late", roles=["towpilot"])
    client.force_login(other)
    client.post(url)
    assert _rows(day) == {"towpilot": "volunteer"}


@pytest.mark.django_db
def test_resync_migration_rebuilds_rows_from_columns(config):
    cfi, tug, stale = _member("cfi"), _member("tug"), _member("stale")
    day = DutyAssignment.objects.create(
        date=date.today() + timedelta(days=3), instructor=cfi, tow_pilot=tug
    )
    # Simulate rows that drifted: one missing, one wrong, one left over.
    DutyAssignmentRole.objects.filter(assignment=day, role_key="instructor").delete()
    DutyAssignmentRole.objects.filter(assignment=day, role_key="towpilot").update(
        member=stale
    )
    DutyAssignmentRole.objects.create(
        assignment=day, role_key="duty_officer", member=stale
    )
    club_row = DutyAssignmentRole.objects.create(
        assignment=day, role_key="wing_runner", member=stale
    )

    resync_migration.resync_role_rows(django_apps, None)

    assert _rows(day) == {
        "instructor": "cfi",
        "towpilot": "tug",
        "wing_runner": "stale",
    }
    assert DutyAssignmentRole.objects.filter(pk=club_row.pk).exists()


@pytest.mark.django_db
def test_ordered_crew_lists_titles_in_order(config):
    config.duty_officer_title = "Field Manager"
    config.save()
    DutyRoleDefinition.objects.create(
        site_configuration=config,
        key="wing_runner",
        display_name="Wing Runner",
        sort_order=200,
    )
    do, tug, runner = _member("do"), _member("tug"), _member("runner")
    day = DutyAssignment.objects.create(date=date.today() + timedelta(days=3))
    day.assign("wing_runner", runner)
    day.assign("towpilot", tug)
    day.assign("duty_officer", do)

    assert [(key, title) for key, title, _ in ordered_crew(day)] == [
        ("duty_officer", "Field Manager"),
        ("towpilot", "Tow Pilot"),
        ("wing_runner", "Wing Runner"),
    ]


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_DEV_MODE=False,
    DEFAULT_FROM_EMAIL="noreply@test.com",
    SITE_URL="https://crew.example.org",
)
def test_preop_email_lists_the_whole_crew(config):
    DutyRoleDefinition.objects.create(
        site_configuration=config,
        key="wing_runner",
        display_name="Wing Runner",
        sort_order=200,
    )
    tomorrow = date.today() + timedelta(days=1)
    day = DutyAssignment.objects.create(date=tomorrow, is_scheduled=True)
    day.assign("instructor", _member("cfi"))
    day.assign("commercial_pilot", _member("ride"))
    day.assign("wing_runner", _member("runner"))

    call_command("send_duty_preop_emails", date=tomorrow.strftime("%Y-%m-%d"))

    recipients = sorted(address for email in mail.outbox for address in email.to)
    assert recipients == [
        "cfi@example.org",
        "ride@example.org",
        "runner@example.org",
    ]
    body = mail.outbox[0].body
    assert body.index("Instructor: Cfi Pilot") < body.index(
        "Commercial Pilot: Ride Pilot"
    )
    assert "Wing Runner: Runner Pilot" in body
