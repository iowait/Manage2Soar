from datetime import date

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from duty_roster.models import DutyAssignment, DutyAssignmentRole
from members.models import Member


@pytest.fixture
def instructor_member():
    return Member.objects.create_user(
        username="sync_instructor",
        email="sync_instructor@example.com",
        password="pass",
        membership_status="Full Member",
        roles=["instructor"],
    )


@pytest.fixture
def tow_member():
    return Member.objects.create_user(
        username="sync_tow",
        email="sync_tow@example.com",
        password="pass",
        membership_status="Full Member",
        roles=["towpilot"],
    )


@pytest.mark.django_db
def test_saving_an_assignment_keeps_its_role_rows(instructor_member):
    """The role rows are the crew: saving the day no longer rebuilds them
    from the old columns, so a row with an empty column survives."""
    assignment = DutyAssignment.objects.create(date=date(2026, 4, 5))
    DutyAssignmentRole.objects.create(
        assignment=assignment, role_key="instructor", member=instructor_member
    )
    assert assignment.instructor_id is None

    assignment.notes = "Windy"
    assignment.save()

    assert (
        DutyAssignment.objects.get(pk=assignment.pk).member_for("instructor")
        == instructor_member
    )


@pytest.mark.django_db
def test_assign_none_removes_the_row(instructor_member):
    assignment = DutyAssignment.objects.create(
        date=date(2026, 4, 12), crew={"instructor": instructor_member}
    )
    assignment.assign("instructor", None)
    assert not DutyAssignmentRole.objects.filter(
        assignment=assignment, role_key="instructor"
    ).exists()


@pytest.mark.django_db
def test_member_for_reads_the_role_row_not_the_column(instructor_member, tow_member):
    assignment = DutyAssignment.objects.create(
        date=date(2026, 4, 19),
        instructor=instructor_member,
    )

    DutyAssignmentRole.objects.update_or_create(
        assignment=assignment,
        role_key="instructor",
        defaults={"member": tow_member, "legacy_role_key": "instructor"},
    )

    assert assignment.member_for("instructor") == tow_member


@pytest.mark.django_db
def test_backfill_assignment_role_rows_command_repairs_missing_rows(instructor_member):
    assignment = DutyAssignment.objects.create(
        date=date(2026, 4, 26),
        instructor=instructor_member,
    )
    DutyAssignmentRole.objects.filter(
        assignment=assignment, role_key="instructor"
    ).delete()

    call_command("backfill_assignment_role_rows")

    repaired = DutyAssignmentRole.objects.get(
        assignment=assignment, role_key="instructor"
    )
    assert repaired.member == instructor_member


@pytest.mark.django_db
def test_sync_role_rows_skips_delete_when_row_absent():
    assignment = DutyAssignment.objects.create(
        date=date(2026, 4, 27),
    )

    with CaptureQueriesContext(connection) as queries:
        assignment.sync_role_rows_from_legacy_fields()

    delete_queries = [
        q["sql"]
        for q in queries.captured_queries
        if "DELETE FROM" in q["sql"] and "duty_roster_dutyassignmentrole" in q["sql"]
    ]
    assert not delete_queries
