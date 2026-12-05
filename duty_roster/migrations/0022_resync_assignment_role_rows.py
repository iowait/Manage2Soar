"""Rebuild every duty day's role rows from its fixed columns.

The crew is moving from the fixed DutyAssignment columns to the role rows.
Rows were kept in step by a post_save signal, but volunteering for an empty
position wrote the column with ``update()``, which skips that signal, so some
rows can be missing or stale. This makes the rows match the columns once,
before code starts reading the rows.
"""

from django.db import migrations

# Position key -> fixed column, as DutyAssignment.LEGACY_ROLE_TO_FIELD.
LEGACY_ROLE_TO_FIELD = {
    "instructor": "instructor",
    "duty_officer": "duty_officer",
    "assistant_duty_officer": "assistant_duty_officer",
    "towpilot": "tow_pilot",
    "commercial_pilot": "commercial_pilot",
    "surge_instructor": "surge_instructor",
    "surge_towpilot": "surge_tow_pilot",
}


def resync_role_rows(apps, schema_editor):
    DutyAssignment = apps.get_model("duty_roster", "DutyAssignment")
    DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")

    for assignment in DutyAssignment.objects.all().iterator():
        rows = {
            row.role_key: row
            for row in DutyAssignmentRole.objects.filter(
                assignment=assignment, role_key__in=LEGACY_ROLE_TO_FIELD
            )
        }
        for role_key, field_name in LEGACY_ROLE_TO_FIELD.items():
            member_id = getattr(assignment, f"{field_name}_id")
            row = rows.get(role_key)
            if member_id:
                if row is None:
                    DutyAssignmentRole.objects.create(
                        assignment=assignment,
                        role_key=role_key,
                        member_id=member_id,
                        legacy_role_key=role_key,
                    )
                elif row.member_id != member_id or row.legacy_role_key != role_key:
                    row.member_id = member_id
                    row.legacy_role_key = role_key
                    row.save(update_fields=["member", "legacy_role_key"])
            elif row is not None:
                row.delete()


class Migration(migrations.Migration):

    dependencies = [
        ("duty_roster", "0021_roster_position_lineup_settings"),
    ]

    operations = [
        migrations.RunPython(resync_role_rows, migrations.RunPython.noop),
    ]
