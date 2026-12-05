"""duty_roster 0023 copies any crew left only in a column into a role row,
then removes the columns; rolling back refills the columns from the rows."""

from datetime import date

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("duty_roster", "0022_resync_assignment_role_rows")]
AFTER = [("duty_roster", "0023_remove_crew_columns")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_columns_move_into_rows_and_back():
    from members.models import Member

    # Members are not touched by this migration; create them normally.
    tug = Member.objects.create_user(username="col_tug")
    do = Member.objects.create_user(username="col_do")
    row_do = Member.objects.create_user(username="row_do")

    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        apps = _migrate(BEFORE)
        DutyAssignment = apps.get_model("duty_roster", "DutyAssignment")
        DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")
        day = DutyAssignment.objects.create(
            date=date(2027, 5, 1), tow_pilot_id=tug.pk, duty_officer_id=do.pk
        )
        # The duty officer already has a row (the truth); the tow pilot is
        # only in its column.
        DutyAssignmentRole.objects.create(
            assignment_id=day.pk, role_key="duty_officer", member_id=row_do.pk
        )

        apps = _migrate(AFTER)
        DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")
        rows = dict(
            DutyAssignmentRole.objects.filter(assignment_id=day.pk).values_list(
                "role_key", "member_id"
            )
        )
        assert rows == {"towpilot": tug.pk, "duty_officer": row_do.pk}

        apps = _migrate(BEFORE)
        DutyAssignment = apps.get_model("duty_roster", "DutyAssignment")
        restored = DutyAssignment.objects.get(pk=day.pk)
        assert restored.tow_pilot_id == tug.pk
        assert restored.duty_officer_id == row_do.pk
    finally:
        _migrate(leaves)
