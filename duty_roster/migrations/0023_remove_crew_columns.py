"""Remove the fixed crew columns from DutyAssignment.

The crew lives in the role rows (DutyAssignmentRole). Before the columns go,
any column value that has no row for its position is copied into one; rows
that exist are left as they are, since they are the source of truth.
"""

from django.db import migrations, models

# Position key -> fixed column.
COLUMNS = {
    "instructor": "instructor",
    "duty_officer": "duty_officer",
    "assistant_duty_officer": "assistant_duty_officer",
    "towpilot": "tow_pilot",
    "commercial_pilot": "commercial_pilot",
    "surge_instructor": "surge_instructor",
    "surge_towpilot": "surge_tow_pilot",
}


def copy_missing_rows(apps, schema_editor):
    DutyAssignment = apps.get_model("duty_roster", "DutyAssignment")
    DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")
    existing = set(
        DutyAssignmentRole.objects.values_list("assignment_id", "role_key")
    )
    new_rows = []
    for assignment in DutyAssignment.objects.all().iterator():
        for role_key, column in COLUMNS.items():
            member_id = getattr(assignment, f"{column}_id")
            if member_id and (assignment.pk, role_key) not in existing:
                new_rows.append(
                    DutyAssignmentRole(
                        assignment_id=assignment.pk,
                        role_key=role_key,
                        member_id=member_id,
                        legacy_role_key=role_key,
                    )
                )
    DutyAssignmentRole.objects.bulk_create(new_rows)


def restore_columns(apps, schema_editor):
    """On rollback, fill the re-added columns from the role rows."""
    DutyAssignment = apps.get_model("duty_roster", "DutyAssignment")
    DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")
    for row in DutyAssignmentRole.objects.filter(
        role_key__in=COLUMNS, member__isnull=False
    ):
        DutyAssignment.objects.filter(pk=row.assignment_id).update(
            **{f"{COLUMNS[row.role_key]}_id": row.member_id}
        )


class Migration(migrations.Migration):

    dependencies = [
        ("duty_roster", "0022_resync_assignment_role_rows"),
    ]

    operations = [
        migrations.RunPython(copy_missing_rows, restore_columns),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="assistant_duty_officer",
        ),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="commercial_pilot",
        ),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="duty_officer",
        ),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="instructor",
        ),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="surge_instructor",
        ),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="surge_tow_pilot",
        ),
        migrations.RemoveField(
            model_name="dutyassignment",
            name="tow_pilot",
        ),
        migrations.AlterField(
            model_name="dutyassignmentrole",
            name="legacy_role_key",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Built-in position this row fills (for club positions that stand in for one).",
                max_length=32,
            ),
        ),
    ]
