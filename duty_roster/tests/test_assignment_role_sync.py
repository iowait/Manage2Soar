from datetime import date

import pytest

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
    """The role rows are the crew: saving the day leaves them alone."""
    assignment = DutyAssignment.objects.create(date=date(2026, 4, 5))
    DutyAssignmentRole.objects.create(
        assignment=assignment, role_key="instructor", member=instructor_member
    )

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
def test_member_for_reads_the_role_row(instructor_member, tow_member):
    assignment = DutyAssignment.objects.create(
        date=date(2026, 4, 19), crew={"instructor": instructor_member}
    )

    DutyAssignmentRole.objects.filter(
        assignment=assignment, role_key="instructor"
    ).update(member=tow_member)

    assert (
        DutyAssignment.objects.get(pk=assignment.pk).member_for("instructor")
        == tow_member
    )
