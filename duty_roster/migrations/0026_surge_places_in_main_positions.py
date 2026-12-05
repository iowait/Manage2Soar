"""Fold the surge positions into Instructor and Tow Pilot.

A surge is now the second place of the Instructor or Tow Pilot position
rather than a position of its own. Each surge_instructor / surge_towpilot
role row becomes a row in the main position, recreated so it sorts after
the primary member (the surge place is the second member). If the surge
member already holds the main position that day, the surge row is dropped.
"""

from django.db import migrations

SURGE_TO_MAIN = {"surge_instructor": "instructor", "surge_towpilot": "towpilot"}


def fold_surge_rows(apps, schema_editor):
    DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")
    for surge_key, main_key in SURGE_TO_MAIN.items():
        for row in DutyAssignmentRole.objects.filter(role_key=surge_key).order_by(
            "pk"
        ):
            already = DutyAssignmentRole.objects.filter(
                assignment_id=row.assignment_id, role_key=main_key, member_id=row.member_id
            ).exists()
            member_id, assignment_id = row.member_id, row.assignment_id
            row.delete()
            if member_id and not already:
                DutyAssignmentRole.objects.create(
                    assignment_id=assignment_id,
                    role_key=main_key,
                    member_id=member_id,
                    legacy_role_key=main_key,
                )


def unfold_surge_rows(apps, schema_editor):
    """On rollback, a main position's second member becomes its surge row."""
    DutyAssignmentRole = apps.get_model("duty_roster", "DutyAssignmentRole")
    for surge_key, main_key in SURGE_TO_MAIN.items():
        assignment_ids = (
            DutyAssignmentRole.objects.filter(role_key=main_key)
            .values_list("assignment_id", flat=True)
            .distinct()
        )
        for assignment_id in assignment_ids:
            rows = list(
                DutyAssignmentRole.objects.filter(
                    assignment_id=assignment_id, role_key=main_key
                ).order_by("pk")
            )
            if len(rows) > 1:
                second = rows[1]
                second.role_key = surge_key
                second.legacy_role_key = surge_key
                second.save(update_fields=["role_key", "legacy_role_key"])


class Migration(migrations.Migration):

    dependencies = [
        ("duty_roster", "0025_duty_standby"),
    ]

    operations = [
        migrations.RunPython(fold_surge_rows, unfold_surge_rows),
    ]
