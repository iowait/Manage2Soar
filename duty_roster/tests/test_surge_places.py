"""A surge is the second place of Instructor or Tow Pilot, not a position."""

import importlib
from datetime import date, timedelta

import pytest
from django.apps import apps as django_apps

from duty_roster.forms import DutyAssignmentForm
from duty_roster.models import DutyAssignment, DutyAssignmentRole
from duty_roster.utils.positions import logsheet_crew_initial, ordered_crew
from members.models import Member
from siteconfig.models import MembershipStatus, SiteConfiguration

fold_migration = importlib.import_module(
    "duty_roster.migrations.0026_surge_places_in_main_positions"
)


@pytest.fixture
def config(db):
    MembershipStatus.objects.get_or_create(
        name="Full Member", defaults={"is_active": True}
    )
    return SiteConfiguration.objects.create(
        club_name="Surge Club",
        domain_name="surge.example.org",
        club_abbreviation="SC",
        surge_instructor_title="Surge Instructor",
        surge_towpilot_title="Surge Tow Pilot",
    )


def _member(username, roles=("instructor", "towpilot")):
    return Member.objects.create_user(
        username=username,
        first_name=username.title(),
        last_name="Flyer",
        email=f"{username}@example.org",
        membership_status="Full Member",
        roles=list(roles),
    )


def _day(**kwargs):
    return DutyAssignment.objects.create(
        date=date.today() + timedelta(days=5), **kwargs
    )


@pytest.mark.django_db
def test_surge_member_is_the_second_place(config):
    primary, surge = _member("primary"), _member("surge")
    day = _day(crew={"instructor": [primary, surge]})
    assert day.member_for("instructor") == primary
    assert day.surge_member("instructor") == surge
    assert day.surge_crew() == {"instructor": surge, "towpilot": None}

    replacement = _member("replacement")
    day.assign_surge("instructor", replacement)
    day = DutyAssignment.objects.get(pk=day.pk)
    assert day.members_for("instructor") == [primary, replacement]
    day.assign_surge("instructor", None)
    assert DutyAssignment.objects.get(pk=day.pk).members_for("instructor") == [primary]


@pytest.mark.django_db
def test_surge_place_carries_the_surge_title(config):
    primary, surge = _member("primary"), _member("surge")
    day = _day(crew={"towpilot": [primary, surge]})
    assert [(t, m) for _k, t, m in ordered_crew(day)] == [
        ("Tow Pilot", primary),
        ("Surge Tow Pilot", surge),
    ]


@pytest.mark.django_db
def test_roster_editor_has_no_surge_fields(config):
    form = DutyAssignmentForm(instance=_day())
    assert "surge_instructor" not in form.fields
    assert "surge_tow_pilot" not in form.fields


@pytest.mark.django_db
def test_logsheet_prefills_surge_from_the_second_place(config):
    primary, surge = _member("primary"), _member("surge")
    day = _day(crew={"instructor": [primary, surge], "towpilot": primary})
    initial = logsheet_crew_initial(day)
    assert initial["duty_instructor"] == primary.pk
    assert initial["surge_instructor"] == surge.pk
    assert initial["surge_tow_pilot"] is None


@pytest.mark.django_db
def test_migration_folds_surge_rows_into_the_main_position(config):
    primary, surge, both = _member("primary"), _member("surge"), _member("both")
    day = _day(crew={"instructor": primary, "towpilot": both})
    # Rows as they were before 0026: separate surge positions.
    DutyAssignmentRole.objects.create(
        assignment=day, role_key="surge_instructor", member=surge
    )
    DutyAssignmentRole.objects.create(
        assignment=day, role_key="surge_towpilot", member=both
    )

    fold_migration.fold_surge_rows(django_apps, None)

    day = DutyAssignment.objects.get(pk=day.pk)
    assert day.members_for("instructor") == [primary, surge]
    assert day.members_for("towpilot") == [both]  # already held it
    assert not DutyAssignmentRole.objects.filter(
        role_key__in=("surge_instructor", "surge_towpilot")
    ).exists()

    fold_migration.unfold_surge_rows(django_apps, None)
    assert DutyAssignmentRole.objects.get(role_key="surge_instructor").member == surge
